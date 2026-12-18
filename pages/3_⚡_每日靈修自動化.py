import streamlit as st
import azure.cognitiveservices.speech as speechsdk
from rapidocr_onnxruntime import RapidOCR
from PIL import Image
try:
    from moviepy.editor import ImageClip, AudioFileClip
except ModuleNotFoundError:
    from moviepy import ImageClip, AudioFileClip
import numpy as np
import re
import os
import html
from datetime import datetime

st.set_page_config(page_title="每日靈修自動化", layout="centered", page_icon="⚡")
st.title("⚡ 每日靈修一鍵自動化")
st.caption("離線 OCR 辨識（無版權阻擋）→ 自動改日期/經文格式 → 固定 +10% 語速出 MP3 → 輸出 1920x1080 / 1080x1920 MP4")

# ==========================================
# 1. 路徑設定（若你的磁碟根目錄後面沒有空格，保持原樣即可）
# ==========================================
DIR_JPG = r"A:\Devotional\Jpg"
DIR_MP3 = r"A:\Devotional\MP3"
DIR_VIDEO_16_9 = r"A:\Devotional\Video"
DIR_VIDEO_9_16 = r"A:\Devotional\Video\Short"

for d in [DIR_JPG, DIR_MP3, DIR_VIDEO_16_9, DIR_VIDEO_9_16]:
    os.makedirs(d, exist_ok=True)

# Azure 設定
AZURE_SPEECH_KEY = st.secrets["AZURE_SPEECH_KEY"]
AZURE_SPEECH_REGION = st.secrets["AZURE_SPEECH_REGION"]

# ==========================================
# 2. 載入離線 OCR 引擎
# ==========================================
@st.cache_resource
def load_ocr():
    return RapidOCR()

ocr = load_ocr()

# ==========================================
# 3. 輔助函式
# ==========================================
def extract_text_from_image(img_path: str) -> list[str]:
    result, _ = ocr(img_path)
    if not result:
        return []
    return [line[1].strip() for line in result if line[1].strip()]

def clean_filename(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|.]', '', name).strip()

def extract_title_from_lines(lines: list[str]) -> str:
    # 尋找第二或三行數字後面的標題，例如 "768 大禮物" -> "大禮物"
    for line in lines[:5]:
        m = re.match(r'^\d+\s+(.+)$', line)
        if m:
            return clean_filename(m.group(1))
    # 若沒匹配到，退而求其次取第二行
    return clean_filename(lines[1]) if len(lines) > 1 else "Devotional"

def format_chinese_text(raw_text: str) -> str:
    # 將日期 18. 12. 2026 或 18.12.2026 轉為 2026年12月18日
    def repl_date(m):
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f"{y}年{mo}月{d}日"
    text = re.sub(r'(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})', repl_date, raw_text)

    # 將經文節數 (羅馬書 8:32) 或 （羅馬書8:32） 轉為 （羅馬書8章32節）
    text = re.sub(r'([\(（][^\)）\d]+?)\s*(\d+)\s*[:：]\s*(\d+)\s*([\)）])', r'\1\2章\3節\4', text)
    return text

def tts_to_mp3(text: str, voice: str, out_path: str, rate: str = "+10%"):
    speech_config = speechsdk.SpeechConfig(subscription=AZURE_SPEECH_KEY, region=AZURE_SPEECH_REGION)
    speech_config.set_speech_synthesis_output_format(
        speechsdk.SpeechSynthesisOutputFormat.Audio16Khz32KBitRateMonoMp3
    )
    synthesizer = speechsdk.SpeechSynthesizer(speech_config=speech_config, audio_config=None)
    safe_text = html.escape(text)
    ssml = f"""<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">
        <voice name="{voice}">
            <prosody rate="{rate}">
                {safe_text}
            </prosody>
        </voice>
    </speak>"""
    result = synthesizer.speak_ssml_async(ssml).get()
    if result.reason == speechsdk.ResultReason.SynthesizingAudioCompleted:
        with open(out_path, "wb") as f:
            f.write(result.audio_data)
    else:
        raise RuntimeError(f"語音生成失敗 ({voice}): {result.cancellation_details.error_details}")

def make_mp4(img_path: str, mp3_path: str, out_mp4_path: str, target_w: int, target_h: int):
    # 將圖片置中放入白色背景畫布
    img = Image.open(img_path).convert("RGB")
    img.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (target_w, target_h), (255, 255, 255))
    paste_x = (target_w - img.width) // 2
    paste_y = (target_h - img.height) // 2
    canvas.paste(img, (paste_x, paste_y))

    audio = AudioFileClip(mp3_path)
    video = ImageClip(np.array(canvas)).set_duration(audio.duration).set_audio(audio)
    video.write_videofile(
        out_mp4_path,
        fps=1,
        codec="libx264",
        audio_codec="aac",
        logger=None
    )
    audio.close()
    video.close()

# ==========================================
# 4. 介面：上傳兩張圖片 → 一鍵預覽 → 一鍵執行
# ==========================================
date_str = datetime.now().strftime("%b %d, %Y")
col_date1, col_date2 = st.columns([2, 1])
with col_date1:
    custom_date = st.text_input("檔案日期前綴：", value=date_str)

col_up1, col_up2 = st.columns(2)
with col_up1:
    zh_file = st.file_uploader("1. 上傳中文靈修圖片", type=["jpg", "jpeg", "png"], key="zh_up")
with col_up2:
    en_file = st.file_uploader("2. 上傳英文靈修圖片", type=["jpg", "jpeg", "png"], key="en_up")

if st.button("🔍 第一步：OCR 辨識文字並預覽", type="primary"):
    if zh_file:
        with open("temp_zh.jpg", "wb") as f:
            f.write(zh_file.getvalue())
        zh_lines = extract_text_from_image("temp_zh.jpg")
        st.session_state["zh_title"] = extract_title_from_lines(zh_lines)
        st.session_state["zh_text"] = format_chinese_text("\n".join(zh_lines))
    if en_file:
        with open("temp_en.jpg", "wb") as f:
            f.write(en_file.getvalue())
        en_lines = extract_text_from_image("temp_en.jpg")
        st.session_state["en_title"] = extract_title_from_lines(en_lines)
        st.session_state["en_text"] = "\n".join(en_lines)
    st.success("OCR 辨識完成！請檢查下方標題與文字是否正確，再按生成按鈕。")

if "zh_text" in st.session_state or "en_text" in st.session_state:
    st.markdown("---")
    if "zh_text" in st.session_state:
        st.subheader("中文內容預覽與微調")
        zh_title = st.text_input("中文標題（不含日期）：", key="zh_title")
        zh_text = st.text_area("中文朗讀內文：", key="zh_text", height=200)
    if "en_text" in st.session_state:
        st.subheader("英文內容預覽與微調")
        en_title = st.text_input("英文標題（不含日期）：", key="en_title")
        en_text = st.text_area("英文朗讀內文：", key="en_text", height=200)

    if st.button("🚀 第二步：自動存圖 + 生成 3 個 MP3 + 合成所有 MP4", type="primary"):
        with st.spinner("正在批次處理圖片、語音與影片，請稍候..."):
            try:
                # 處理中文
                if "zh_text" in st.session_state and zh_file:
                    base_zh = f"{custom_date} {zh_title}"
                    zh_img_out = os.path.join(DIR_JPG, f"{base_zh}.jpg")
                    Image.open("temp_zh.jpg").convert("RGB").save(zh_img_out, "JPEG")

                    # 粵語（曉佳）+10%
                    mp3_yue = os.path.join(DIR_MP3, f"{base_zh}（粵語）.mp3")
                    tts_to_mp3(zh_text, "zh-HK-HiuGaaiNeural", mp3_yue, "+10%")
                    make_mp4(zh_img_out, mp3_yue, os.path.join(DIR_VIDEO_16_9, f"{base_zh}（粵語）.mp4"), 1920, 1080)
                    make_mp4(zh_img_out, mp3_yue, os.path.join(DIR_VIDEO_9_16, f"{base_zh}（粵語）.mp4"), 1080, 1920)

                    # 國語（曉曉）+10%
                    mp3_man = os.path.join(DIR_MP3, f"{base_zh}（國語）.mp3")
                    tts_to_mp3(zh_text, "zh-CN-XiaoxiaoNeural", mp3_man, "+10%")
                    make_mp4(zh_img_out, mp3_man, os.path.join(DIR_VIDEO_16_9, f"{base_zh}（國語）.mp4"), 1920, 1080)
                    make_mp4(zh_img_out, mp3_man, os.path.join(DIR_VIDEO_9_16, f"{base_zh}（國語）.mp4"), 1080, 1920)

                # 處理英文
                if "en_text" in st.session_state and en_file:
                    base_en = f"{custom_date} {en_title}"
                    en_img_out = os.path.join(DIR_JPG, f"{base_en}.jpg")
                    Image.open("temp_en.jpg").convert("RGB").save(en_img_out, "JPEG")

                    # 英語（Jenny）+10%，不加後綴
                    mp3_en = os.path.join(DIR_MP3, f"{base_en}.mp3")
                    tts_to_mp3(en_text, "en-US-JennyNeural", mp3_en, "+10%")
                    make_mp4(en_img_out, mp3_en, os.path.join(DIR_VIDEO_16_9, f"{base_en}.mp4"), 1920, 1080)
                    make_mp4(en_img_out, mp3_en, os.path.join(DIR_VIDEO_9_16, f"{base_en}.mp4"), 1080, 1920)

                st.success("全部完成！圖片、MP3 與 1920x1080 / 1080x1920 MP4 均已自動存入 A:\\Devotional 對應資料夾。")
            except Exception as e:
                st.error(f"處理過程中發生錯誤：{e}")
