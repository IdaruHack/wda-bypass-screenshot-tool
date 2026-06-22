"""生成带文字的测试图，用于验证 OCR 链路。"""
from PIL import Image, ImageDraw, ImageFont
import os

img = Image.new("RGB", (600, 400), "white")
draw = ImageDraw.Draw(img)

# 尝试加载中文字体
font_paths = [
    "C:/Windows/Fonts/msyh.ttc",     # 微软雅黑
    "C:/Windows/Fonts/simhei.ttf",   # 黑体
    "C:/Windows/Fonts/arial.ttf",
]
font_large = None
font_small = None
for fp in font_paths:
    if os.path.isfile(fp):
        try:
            font_large = ImageFont.truetype(fp, 36)
            font_small = ImageFont.truetype(fp, 22)
            print(f"使用字体: {fp}")
            break
        except Exception:
            pass

if font_large is None:
    font_large = ImageFont.load_default()
    font_small = ImageFont.load_default()

draw.text((40, 30),  "截图工具 OCR 测试", fill="black", font=font_large)
draw.text((40, 90),  "PaddleOCR 中文识别", fill="blue", font=font_large)
draw.text((40, 150), "The quick brown fox jumps over the lazy dog.", fill="green", font=font_small)
draw.text((40, 190), "数字测试: 1234567890", fill="red", font=font_small)
draw.text((40, 230), "符号测试: !@#$%^&*()_+-=", fill="purple", font=font_small)
draw.text((40, 270), "混合: Hello 世界 2026", fill="orange", font=font_small)

# 画个矩形增加复杂度
draw.rectangle([40, 310, 560, 380], outline="black", width=2)
draw.text((50, 320), "DeepSeek 解读测试", fill="black", font=font_small)

out = os.path.join(os.path.dirname(__file__), "ocr_test_image.png")
img.save(out)
print(f"测试图已保存: {out}")
print(f"尺寸: {img.size}")
