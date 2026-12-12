"""Small synthetic road scenes with known boxes, for the portable demonstration."""

import io
import random

from PIL import Image, ImageDraw

MEMBERS = ("An", "Bình", "Chi")


def scene(index):
    rng = random.Random(index)
    width, height = 640, 360
    horizon = rng.randrange(110, 172)
    vanishing = rng.randrange(160, 480)
    road_left = vanishing - 450
    road_right = vanishing + 450
    canvas = Image.new("RGB", (width, height), rng.choice(("#acd7ef", "#ead8af", "#acbfd2", "#7089ad")))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, horizon, width, height), fill=rng.choice(("#577b51", "#8a7f5f", "#648277")))
    for left in range(-25, 640, 23):
        top = horizon - rng.randint(8, 75)
        draw.rectangle((left, top, left + rng.randint(14, 32), horizon),
                       fill=rng.choice(("#506a76", "#9aa9a2", "#798a94", "#b9a88e")))
        for y in range(top + 5, horizon, 11):
            draw.rectangle((left + 4, y, left + 8, y + 4), fill="#d6d9c6")
    draw.polygon([(vanishing - 26, horizon), (vanishing + 26, horizon),
                  (road_right, height), (road_left, height)], fill="#4c5155")
    for offset in (-175, 175):
        draw.line([(vanishing + offset // 15, horizon), (vanishing + offset, height)],
                  fill="#d7d3b6", width=4)
    for i in range(4):
        y = horizon + (height - horizon) * (i + 1) ** 2 // 25
        draw.line([(vanishing, y), (vanishing, y + 5 + i * 3)], fill="#f6e6bb", width=2+i)
    labels = []
    for i in range(4):
        x = int((i + .55) * width / 4) + rng.randint(-24, 23)
        y = rng.randint(horizon + 38, height - 64)
        w, h = rng.randint(45, 97), rng.randint(26, 46)
        w = min(w, width - x - 3)
        c = rng.choice(("#d46347", "#f4d871", "#81a5ca", "#d4e2dd", "#a55f7d"))
        draw.ellipse((x-7,y+h-10,x+w+7,y+h+4),fill="#373b3d")
        draw.rounded_rectangle((x,y+7,x+w,y+h-2),radius=8,fill=c,outline="#29383e",width=2)
        draw.rounded_rectangle((x+8,y,x+w-8,y+16),radius=7,fill=c)
        draw.rounded_rectangle((x+11,y+4,x+w-11,y+17),radius=5,fill="#293b48")
        draw.rectangle((x+6,y+h-9,x+13,y+h-5),fill="#f9d6a8")
        draw.rectangle((x+w-13,y+h-9,x+w-6,y+h-5),fill="#f9d6a8")
        labels.append({"cls":2,"box":[x,y,x+w,y+h]})
    output = io.BytesIO()
    canvas.save(output, format="PNG")
    return output.getvalue(), width, height, labels


def items():
    for i in range(20):
        data, w, h, gt = scene(i)
        preds = [{**box, "conf": .96} for box in gt]
        if i < 3:
            preds[0] = {**preds[0], "cls": 4}
            preds += [{"cls": 1, "box": [20, 18+j*10, 32, 28+j*10], "conf": .36}
                      for j in range(9)]
        elif i < 6:
            preds[0] = {**preds[0], "cls": 4}
        elif i >= 8 and i % 3 == 0:
            preds = preds[:3]
        yield (f"minh-hoa-{i+1:02}.png", data, "image/png", w, h, preds, gt if i < 8 else None)
