"""Code-rendered SLG simulation artwork. No external game assets are used."""
from __future__ import annotations

import io
import random
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter


def font(size, bold=False):
    names = (["/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"] if bold
             else ["/System/Library/Fonts/Supplemental/Arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"])
    for name in names:
        if Path(name).exists():
            return ImageFont.truetype(name, size)
    return ImageFont.load_default(size=size)


@lru_cache(maxsize=64)
def render_scene(screen: str, flags: tuple[bool, ...]) -> bytes:
    rng = random.Random(42)
    im = Image.new("RGB", (540, 960), "#263a33")
    d = ImageDraw.Draw(im)
    # Terrain, waterways and tiled ground.
    for y in range(960):
        t = y / 960
        d.line((0, y, 540, y), fill=(int(42 + t * 16), int(60 + t * 17), int(48 + t * 10)))
    d.polygon([(420, 0), (540, 0), (540, 960), (448, 960), (372, 750), (478, 590), (432, 410), (495, 220)], fill="#294b4e")
    d.line([(440, 0), (510, 180), (448, 410), (495, 590), (395, 750), (472, 960)], fill="#426463", width=9)
    for i in range(300):
        x, y = rng.randrange(540), rng.randrange(960)
        if x < 410:
            d.line((x, y, x + 2, y - 2), fill=rng.choice(["#4d6046", "#344736", "#586346"]))
    # Isometric streets.
    for points in [[(-60, 540), (280, 370), (630, 550)], [(-80, 730), (300, 540), (550, 665)], [(30, 880), (430, 680)], [(100, 390), (420, 820)]]:
        d.line(points, fill="#5c604c", width=27)
        d.line(points, fill="#7c7860", width=17)
        d.line(points, fill="#85806a", width=1)

    def tree(x, y, size=1):
        s = size
        d.ellipse((x - 15*s, y - 4*s, x + 18*s, y + 9*s), fill="#253b31")
        d.rectangle((x - 2*s, y - 12*s, x + 2*s, y + 3*s), fill="#645540")
        for off, width in [(0, 18), (-9, 15), (-17, 11)]:
            d.polygon([(x, y - (45-off)*s), (x-width*s, y+off*s), (x+width*s, y+off*s)], fill="#254539", outline="#46604a")

    for _ in range(65):
        x, y = rng.choice([rng.randint(-10, 85), rng.randint(430, 550)]), rng.randint(100, 940)
        tree(x, y, rng.uniform(.7, 1.4))

    def building(x, y, w=60, h=48, roof="#65717a", tower=False):
        # Footprint shadow, stone foundation, sunlit walls, ridged roof.
        d.ellipse((x-w-7, y-12, x+w+18, y+38), fill="#273c31")
        d.polygon([(x-w, y), (x, y+w*.5), (x+w, y), (x, y-w*.5)], fill="#a69c7c", outline="#c3b38d")
        left = [(x-w+5, y-5), (x, y+w*.5-5), (x, y+w*.5-h), (x-w+5, y-h)]
        right = [(x, y+w*.5-5), (x+w-5, y-5), (x+w-5, y-h), (x, y+w*.5-h)]
        d.polygon(left, fill="#9c947b", outline="#5e6254")
        d.polygon(right, fill="#697368", outline="#505f57")
        d.polygon([(x-w-3, y-h), (x, y-h+w*.5), (x+w+3, y-h), (x, y-h-w*.56)], fill=roof, outline="#a6a98b")
        d.line([(x-w+3, y-h), (x, y-h-w*.4), (x+w-3, y-h)], fill="#a4afa0", width=2)
        for k in range(3):
            wx, wy = x-w+16+k*15, y-h+17+k*7
            d.polygon([(wx, wy), (wx+6, wy+3), (wx+6, wy+12), (wx, wy+9)], fill="#2a3b35")
        if tower:
            for tx, ty in [(x-w+8, y-7), (x+w-8, y-7), (x, y+w*.5-8)]:
                th = h + 35
                d.rectangle((tx-12, ty-th, tx+12, ty-4), fill="#9c9981", outline="#535e53")
                d.polygon([(tx-17, ty-th), (tx, ty-th-26), (tx+17, ty-th)], fill="#4c6466", outline="#bac0a3")
                d.rectangle((tx-3, ty-th+13, tx+3, ty-th+24), fill="#293f39")

    for args in [(145, 495, 45, 35, "#697466", False), (345, 500, 48, 32, "#846e54", False),
                 (110, 640, 47, 42, "#7e6956", False), (350, 660, 49, 36, "#597275", False),
                 (250, 800, 55, 40, "#7f715b", False), (248, 615, 78, 73, "#52696e", True)]:
        building(*args)
    # City fortification.
    wall = [(60, 735), (250, 835), (445, 735)]
    d.line(wall, fill="#4a594b", width=22)
    d.line([(60, 726), (250, 826), (445, 726)], fill="#a39a7e", width=14)
    for x, y in [(60, 726), (250, 826), (445, 726)]:
        building(x, y, 20, 25, "#5b7172", True)
    # Banners and location label.
    d.line((268, 485, 268, 443), fill="#c2ae7c", width=2)
    d.polygon([(270, 443), (294, 449), (270, 465)], fill="#a64e3c")
    d.rounded_rectangle((178, 686, 320, 715), radius=4, fill="#1b2b28", outline="#9c956f")
    d.text((195, 692), "CITADEL  /  LV.12", font=font(13, True), fill="#e2d8b8")
    # Vignette makes the simulation HUD legible.
    shade = Image.new("RGBA", im.size)
    sd = ImageDraw.Draw(shade)
    for y in range(960):
        opacity = int(max(0, 1-y/460)*210 + max(0, (y-810)/150)*220)
        sd.line((0, y, 540, y), fill=(12, 21, 20, min(235, opacity)))
    im = Image.alpha_composite(im.convert("RGBA"), shade)
    d = ImageDraw.Draw(im)
    d.text((24, 24), "IRONHAVEN", font=font(28, True), fill="#e8ddba")
    d.text((26, 61), "SLG SIMULATION  /  SECTOR 07", font=font(10), fill="#acb5a1")
    for x, value, label in [(28, "128.4K", "WOOD"), (195, "96.2K", "STONE"), (364, "42.8K", "FOOD")]:
        d.rounded_rectangle((x-4, 94, x+142, 140), radius=5, fill="#202f29", outline="#57614c")
        d.text((x+6, 101), value, font=font(18, True), fill="#e8dfc3")
        d.text((x+6, 123), label, font=font(8), fill="#a5ac94")

    def panel(box, title, subtitle, accent=False, number=""):
        l, t, r, b = [int(v*(540 if i%2 == 0 else 960)) for i, v in enumerate(box)]
        d.rounded_rectangle((l, t, r, b), radius=7, fill="#1c2c28", outline="#a39160" if accent else "#687158", width=2)
        d.rectangle((l+1, t+13, l+3, b-13), fill="#c6b071" if accent else "#829678")
        if number:
            d.text((r-34, t+16), number, font=font(20, True), fill="#a99d76")
        d.text((l+16, t+22), title, font=font(16, True), fill="#ede5c9")
        d.text((l+16, t+47), subtitle, font=font(11), fill="#a5af98")

    if screen == "city":
        for box, title, sub, n in [((.05,.18,.45,.29),"DAILY QUESTS","Collect your rewards","01"),
            ((.55,.18,.95,.29),"ALLIANCE","Help your allies","02"),
            ((.05,.34,.45,.45),"CITY QUEUES","Build & train","03"),
            ((.55,.34,.95,.45),"WORLD MAP","Gather resources","04")]:
            panel(box, title, sub, number=n)
    else:
        title = {"daily": "DAILY QUESTS", "alliance": "ALLIANCE CENTER", "queues": "CITY MANAGEMENT", "world": "RESOURCE EXPEDITION"}[screen]
        d.rounded_rectangle((26, 172, 514, 272), radius=7, fill="#1c2c28", outline="#687158")
        d.text((49, 197), title, font=font(24, True), fill="#ede5c9")
        d.text((49, 235), "COMMAND YOUR NEXT MOVE", font=font(11), fill="#a5af98")
        daily, help_, build, train, march = flags
        if screen == "daily":
            panel((.15,.58,.85,.68), "REWARDS COLLECTED" if daily else "CLAIM ALL REWARDS", "All daily rewards received" if daily else "Free rewards available", accent=True)
            if daily: panel((.15,.78,.85,.86), "QUESTS COMPLETE", "Daily rewards verified")
        elif screen == "alliance":
            panel((.15,.58,.85,.68), "ALL MEMBERS HELPED" if help_ else "HELP ALL MEMBERS", "Alliance request list", accent=True)
            if help_: panel((.15,.78,.85,.86), "HELP COMPLETE", "No pending help requests")
        elif screen == "queues":
            panel((.15,.50,.85,.59), "CONSTRUCTION ACTIVE" if build else "START CONSTRUCTION", "Queue occupied" if build else "One builder available", accent=True)
            panel((.15,.65,.85,.74), "TRAINING ACTIVE" if train else "START TRAINING", "Queue occupied" if train else "Barracks ready", accent=True)
        else:
            panel((.15,.58,.85,.68), "GATHERING IN PROGRESS" if march else "DISPATCH GATHERERS", "Wood expedition", accent=True)
            if march: panel((.15,.78,.85,.86), "MARCH CONFIRMED", "Gathering expedition active")
    d.line((26, 881, 514, 881), fill="#687158")
    d.text((27, 895), "SIMULATION", font=font(11, True), fill="#cfb77a")
    d.text((27, 918), "Demo environment. No real game connected.", font=font(11), fill="#a5af98")
    d.text((448, 899), "S07", font=font(24, True), fill="#e8ddba")
    buf = io.BytesIO()
    im.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()
