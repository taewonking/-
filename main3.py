import streamlit as st
from google import genai
from google.genai import errors, types
from pydantic import BaseModel
from PIL import Image, ImageOps
import html
import io
import time

# 서버가 붐비면(503) 위에서부터 차례로 다시 시도
MODELS = ["gemini-3.5-flash-lite", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash"]

# ── 페이지 설정 ────────────────────────────────────────────
st.set_page_config(page_title="메뉴지니 🍜", page_icon="🍜", layout="centered")

st.markdown("""
<style>
.header { background: linear-gradient(135deg,#ea580c,#f97316); padding: 20px; border-radius: 12px; color: white; margin-bottom: 16px; }
.header h1 { margin: 0; font-size: 28px; }
.header p { margin: 4px 0 0; opacity: 0.9; font-size: 14px; }
.top-pick { background: linear-gradient(135deg,#fff7ed,#fef3c7); border: 2px solid #fcd34d; border-radius: 12px; padding: 12px 16px; margin-bottom: 12px; color: #1f2937; }
.menu-card { border: 1px solid #e5e7eb; border-radius: 12px; padding: 14px; margin-bottom: 8px; background: white; color: #1f2937; }
.menu-card-rec { border: 1.5px solid #fb923c; border-radius: 12px; padding: 14px; margin-bottom: 8px; background: linear-gradient(135deg,#fff7ed,#fff); color: #1f2937; }
.tag { display: inline-block; background: #f3f4f6; color: #4b5563; border-radius: 20px; padding: 2px 9px; font-size: 12px; margin: 2px; }
.allergy-warn { background: #fef2f2; border-radius: 8px; padding: 6px 10px; color: #dc2626; font-size: 13px; margin-top: 6px; }
.rec-reason { background: #fff7ed; border-radius: 8px; padding: 6px 10px; color: #92400e; font-size: 13px; margin-top: 6px; }
</style>
""", unsafe_allow_html=True)

LANGS = {
    "🇰🇷 한국어": "Korean",
    "🇺🇸 English": "English",
    "🇯🇵 日本語": "Japanese",
    "🇨🇳 中文": "Chinese",
    "🇫🇷 Français": "French",
    "🇪🇸 Español": "Spanish",
    "🇩🇪 Deutsch": "German",
}
DIETS = ["없음", "채식 (Vegetarian)", "비건 (Vegan)", "할랄 (Halal)", "글루텐프리 (Gluten-free)"]
ALLERGIES = ["견과류", "해산물", "유제품", "계란", "밀", "콩"]
SPICE = ["상관없음", "약하게", "보통", "맵게"]


# ── AI 응답 형식 (이 구조대로만 답하도록 강제) ─────────────────
class MenuItem(BaseModel):
    name: str
    originalName: str
    price: str
    emoji: str
    description: str
    tags: list[str]
    allergyWarning: str | None
    recommended: bool
    recommendReason: str | None


class MenuResult(BaseModel):
    restaurantType: str
    allNames: list[str]  # 메뉴판 글자부터 전부 옮겨 적게 해서 빠뜨리는 것 방지
    items: list[MenuItem]
    topPick: str | None
    localSpecialty: str | None


def esc(text):
    """AI가 준 글자를 HTML에 안전하게 넣기 (줄바꿈, < > 때문에 카드가 깨지는 것 방지)"""
    return html.escape(" ".join(str(text or "").split()))


def prepare_image(file):
    """폰 사진 회전 바로잡기 + 크기 줄이기 → JPEG"""
    img = ImageOps.exif_transpose(Image.open(file)).convert("RGB")
    img.thumbnail((2560, 2560))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def analyze(image_bytes, lang_label, diet, allergies, spice):
    prompt = f"""You are MenuGenie, an expert food and menu analysis AI.
Analyze the menu photo.

User preferences:
- Language for response: {lang_label}
- Diet type: {diet}
- Allergies: {', '.join(allergies) if allergies else 'none'}
- Spice preference: {spice}

Fields:
- restaurantType: brief description of cuisine type
- allNames: FIRST copy the original name of EVERY dish printed on the menu, going column by column, section by section. Do not skip, merge or summarize
- items: one entry for EVERY name in allNames, in the same order. len(items) must equal len(allNames)
- name: translated name in {lang_label}
- originalName: original name on menu
- price: price as shown, or empty string if not shown
- emoji: single most relevant food emoji
- description: 1 short sentence about ingredients, taste, texture in {lang_label}
- tags: short tags in {lang_label}
- allergyWarning: warning in {lang_label} if the item contains or may contain the user's allergens, else null
- recommended: true for 2-4 best matching items, false for others
- recommendReason: why this suits the user in {lang_label} if recommended, else null
- topPick: name of the single best recommended item
- localSpecialty: most iconic local dish name if visible, else null

Rules:
- List the whole menu, even if it has 50+ dishes and even if a dish does not suit the user. Preferences only affect "recommended", never which items are listed
- If dishes with the same name appear in different sections, list each one and include the section in its name
- Never recommend an item that conflicts with the user's allergies or diet type
- If the photo is not a menu, return an empty items list"""

    client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
    best, last_error = None, None
    for model in MODELS:
        try:
            response = client.models.generate_content(
                model=model,
                contents=[types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"), prompt],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=MenuResult,
                ),
            )
            if not response.text:
                raise ValueError("AI가 빈 응답을 보냈습니다")
            result = MenuResult.model_validate_json(response.text).model_dump()
        except (errors.ServerError, ValueError) as e:  # 서버 과부하, 빈 응답, 중간에 잘린 응답
            print(f"[MenuGenie] {model} 실패: {e}")
            last_error = e
            time.sleep(2)
            continue
        except errors.ClientError:
            if best:  # 이미 받아둔 결과가 있으면 그거라도 보여줌
                break
            raise

        got, total = len(result["items"]), len(result["allNames"])
        print(f"[MenuGenie] {model}: 메뉴 {total}개 중 {got}개 분석")
        if best is None or got > len(best["items"]):
            best = result
        if got >= total * 0.9:
            break

    if best is None:
        raise last_error
    result = best

    # 알레르기 경고가 붙은 메뉴는 AI가 추천했더라도 추천에서 제외
    if allergies:
        for item in result["items"]:
            if item["allergyWarning"]:
                item["recommended"] = False
    rec_names = [i["name"] for i in result["items"] if i["recommended"]]
    if result["topPick"] not in rec_names:
        result["topPick"] = rec_names[0] if rec_names else None
    return result


def render_items(item_list):
    for item in item_list:
        is_rec = item["recommended"]
        card_class = "menu-card-rec" if is_rec else "menu-card"
        rec_badge = ' <span style="background:#fb923c;color:white;border-radius:20px;padding:2px 8px;font-size:11px;font-weight:700">추천</span>' if is_rec else ""
        tags_html = "".join(f'<span class="tag">{esc(tag)}</span>' for tag in item["tags"])
        allergy_html = f'<div class="allergy-warn">⚠️ {esc(item["allergyWarning"])}</div>' if item["allergyWarning"] else ""
        reason_html = f'<div class="rec-reason">💡 {esc(item["recommendReason"])}</div>' if is_rec and item["recommendReason"] else ""

        st.markdown(f"""
<div class="{card_class}">
  <div style="display:flex;justify-content:space-between;align-items:flex-start">
    <div>
      <span style="font-weight:700;font-size:16px">{esc(item['name'])}</span>{rec_badge}<br>
      <span style="color:#6b7280;font-size:12px">{esc(item['originalName'])}</span><br>
      <span style="color:#6b7280;font-size:13px">{esc(item['price'])}</span>
    </div>
    <span style="font-size:28px">{esc(item['emoji']) or '🍽️'}</span>
  </div>
  <p style="font-size:13.5px;color:#374151;margin:10px 0 6px;line-height:1.6">{esc(item['description'])}</p>
  <div>{tags_html}</div>{allergy_html}{reason_html}
</div>
""", unsafe_allow_html=True)


def show_result(result, allergies):
    st.divider()
    items = result["items"]
    if not items:
        st.warning("메뉴를 찾지 못했습니다. 글자가 잘 보이는 메뉴판 사진으로 다시 시도해주세요.")
        return

    if result["topPick"]:
        st.markdown(f"""
<div class="top-pick">
  🏆 <strong>TOP PICK</strong><br>
  <span style="font-size:18px;font-weight:800">{esc(result['topPick'])}</span>
</div>
""", unsafe_allow_html=True)

    rec_items = [i for i in items if i["recommended"]]
    tab_rec, tab_all = st.tabs([f"✨ 추천 메뉴 ({len(rec_items)})", f"📋 전체 메뉴 ({len(items)})"])
    with tab_rec:
        if rec_items:
            render_items(rec_items)
        else:
            st.info("추천 항목이 없습니다. 전체 메뉴를 확인해보세요.")
    with tab_all:
        render_items(items)

    if allergies:
        st.caption("⚠️ 알레르기 정보는 AI의 추정입니다. 주문 전에 꼭 직원에게 확인하세요.")

st.markdown("""
<div class="header">
  <h1>🍜 메뉴지니</h1>
  <p>메뉴판 사진 한 장으로 나에게 딱 맞는 메뉴를</p>
</div>
""", unsafe_allow_html=True)

with st.sidebar:
    st.markdown("### ⚙️ 내 취향 설정")
    lang_key = st.selectbox("🌍 언어", list(LANGS.keys()))
    lang_label = LANGS[lang_key]
    diet = st.selectbox("🥗 식단 유형", DIETS)
    allergies = st.multiselect("⚠️ 알레르기", ALLERGIES)
    spice = st.select_slider("🌶️ 매운맛", options=SPICE)
    st.divider()
    st.caption("Powered by Gemini AI")

uploaded = st.file_uploader("📷 메뉴판 사진 업로드", type=["jpg", "jpeg", "png", "webp"])

if uploaded:
    st.image(uploaded, width="stretch")
    prefs = (lang_label, diet, tuple(allergies), spice)

    if st.button("🔍 메뉴 분석하기", type="primary", width="stretch"):
        st.session_state.pop("saved", None)
        with st.spinner("분석 중... 잠시만 기다려주세요 🍜"):
            try:
                result = analyze(prepare_image(uploaded), *prefs)
                st.session_state["saved"] = {"file": uploaded.file_id, "prefs": prefs, "result": result}
            except Exception as e:
                msg = str(e)
                if "429" in msg:
                    st.error("사용량 한도를 넘었습니다. 잠시 후 다시 시도해주세요.")
                elif "503" in msg:
                    st.error("AI 서버가 붐빕니다. 잠시 후 다시 시도해주세요.")
                elif "GEMINI_API_KEY" in msg or "API key" in msg:
                    st.error("API 키 설정에 문제가 있습니다. Streamlit Secrets를 확인해주세요.")
                else:
                    st.error("분석에 실패했습니다. 다시 시도해주세요.")
                print(f"[MenuGenie] {type(e).__name__}: {e}")  # 자세한 내용은 Streamlit 로그에서 확인

    # 결과를 저장해두고 보여줘서, 취향 설정을 바꿔도 사라지지 않음
    saved = st.session_state.get("saved")
    if saved and saved["file"] == uploaded.file_id:
        if saved["prefs"] != prefs:
            st.warning("취향 설정이 바뀌었습니다. 아래는 이전 설정 기준이니 다시 분석해주세요.")
        show_result(saved["result"], saved["prefs"][2])
else:
    st.info("👆 메뉴판 사진을 업로드하면 AI가 분석해드립니다.")
