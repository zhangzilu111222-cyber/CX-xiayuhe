#!/usr/bin/env python3
"""Draw a proposed position on the analyzed still only (Pillow required).

Return JSON status: rendered (new file), skipped (no image or older non-mark plan),
or error (invalid input; nonzero exit). Use a new output path on every call.
"""
import argparse
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

def fraction(value, name, positive=False):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not 0 <= value <= 1
            or positive and value == 0):
        raise ValueError(f"{name} must be in {'(0, 1]' if positive else '[0, 1]'}")
    return value

def dashed(draw, points, width, color, dash=10):
    phase = 0.0
    for (x, y), (xx, yy) in zip(points, points[1:]):
        length = math.hypot(xx-x, yy-y)
        done = 0.0
        while length - done > 1e-8:
            limit = dash if phase < dash else 2*dash
            part = min(length-done, limit-phase)
            if part <= 1e-8:
                phase = limit % (2*dash)
                continue
            if phase < dash:
                f, g = done/length, (done+part)/length
                draw.line((x+(xx-x)*f,y+(yy-y)*f,x+(xx-x)*g,y+(yy-y)*g),
                          fill=color,width=width)
            done += part
            phase = (phase+part) % (2*dash)

def draw_framing(image, framing):
    if not isinstance(framing, dict):
        raise ValueError("framing required for a photo without a ground anchor")
    box = framing.get("box")
    if not isinstance(box, list) or len(box) != 4:
        raise ValueError("expected framing.box [left, top, right, bottom]")
    with Image.open(image) as im:
        source = ImageOps.exif_transpose(im).convert("RGB")
    source.thumbnail((1200, 900))
    w, h = source.size
    bounds = tuple(round(fraction(v, "framing.box") * size)
                   for v, size in zip(box, (w, h, w, h)))
    left, top, right, bottom = bounds
    if right - left < 8 or bottom - top < 8:
        raise ValueError("framing crop is too small")
    panel = source.crop(bounds)
    # Keep both panels legible on a phone, including for a wide source image.
    panel.thumbnail((900, h))
    if panel.height < h:
        scale = min(h / panel.height, 1200 / panel.width)
        panel = panel.resize((round(scale * panel.width), round(scale * panel.height)), Image.Resampling.LANCZOS)
    show = framing.get("show_figure", True)
    if not isinstance(show, bool):
        raise ValueError("show_figure must be boolean")
    if show:
        width, height = panel.size
        x = fraction(framing.get("subject_x"), "subject_x") * (width - 1)
        radius = min(width * .11, height * .095, x / 2, (width - 1 - x) / 2)
        if radius < 3:
            raise ValueError("subject too close to edge for portrait guide")
        y = height * .29
        outline = ImageDraw.Draw(panel)
        head = [(x + radius * math.cos(i * math.pi / 36),
                 y + 1.24 * radius * math.sin(i * math.pi / 36)) for i in range(73)]
        shoulders = [(x - 2*radius, height-1), (x - 1.9*radius, y+2*radius),
                     (x - .55*radius, y+1.45*radius), (x - .45*radius, y+1.13*radius)]
        for points in (head, shoulders, [(2*x-px, py) for px, py in shoulders]):
            dashed(outline, points, 5, "#242424")
            dashed(outline, points, 2, "white")
    ImageDraw.Draw(source).rectangle((left, top, right-1, bottom-1), outline="#ffd45c", width=3)
    result = Image.new("RGB", (w+8+panel.width, h), "#f6f4ee")
    result.paste(source)
    result.paste(panel, (w+8, (h-panel.height)//2))
    return result


def check_recipe(recipe):
    if not isinstance(recipe, dict) or not isinstance(recipe.get("name"), str) or not recipe["name"].strip():
        raise ValueError("photo requires a named filter or 原片")
    strength = recipe.get("strength")
    if recipe["name"] == "原片":
        if strength is not None:
            raise ValueError("original has no filter strength")
    elif type(strength) is not int or not 0 <= strength <= 100:
        raise ValueError("filter strength must be an integer from 0 to 100")
    settings = recipe.get("adjustments")
    if not isinstance(settings, list) or not 3 <= len(settings) <= 5:
        raise ValueError("provide 3 to 5 numeric Photos adjustments")
    names = set()
    for entry in settings:
        if not isinstance(entry, dict) or type(entry.get("value")) is not int:
            raise ValueError("each adjustment needs an integer value")
        control = entry.get("control")
        if not isinstance(control, str) or not control.strip() or control.strip() in names:
            raise ValueError("each adjustment needs a distinct control")
        names.add(control.strip())


def render(image, output, plan):
    if not isinstance(plan, dict) or plan.get("version") not in {"0.3", "0.4", "0.5", "0.6"}:
        raise ValueError("unsupported plan version")
    decision = plan.get("decision")
    if not isinstance(decision, dict):
        raise ValueError("decision required")
    mode = decision.get("mode")
    position = plan.get("position")
    anchor = position.get("subject_anchor") if isinstance(position, dict) else None
    overlay = plan.get("overlay")
    current = plan["version"] == "0.6"
    if current and image.is_file():
        check_recipe(plan.get("filter"))
    if mode in {"recapture", "uncertain"}:
        if anchor is not None or overlay is not None:
            raise ValueError("a non-mark plan cannot contain overlay coordinates")
        if current and (image.is_file() or plan.get("framing") is not None):
            result = draw_framing(image, plan.get("framing"))
            with output.open("xb") as file:
                result.save(file, format="PNG")
            return {"status":"rendered","style":"framing"}
        return {"status":"skipped","mode":mode,"next_step":decision.get("next_step")}
    if mode != "mark" or not isinstance(anchor, dict) or not isinstance(overlay, dict):
        raise ValueError("mark requires anchor and overlay")
    x = fraction(anchor.get("x"), "x")
    y = fraction(anchor.get("y"), "y")
    style = overlay.get("style")
    if style not in {"figure", "anchor"}:
        raise ValueError("invalid overlay style")
    raw_h = overlay.get("figure_height_ratio")
    h = fraction(raw_h,"height",True) if style == "figure" and raw_h is not None else None
    with Image.open(image) as im:
        base = ImageOps.exif_transpose(im).convert("RGBA")
    base.thumbnail((2400,2400))
    w, ht = base.size
    if min(w,ht) < 32:
        raise ValueError("image is too small")
    fx,fy = x*(w-1), y*(ht-1)
    crop = overlay.get("crop")
    layer = Image.new("RGBA",base.size)
    d = ImageDraw.Draw(layer)
    box = (0,0,w-1,ht-1)
    if crop is not None:
        if not isinstance(crop,dict) or crop.get("ratio") not in {"3:4","4:3","9:16","16:9","1:1"}:
            raise ValueError("unsupported crop ratio")
        cx = fraction(crop.get("center_x"), "crop center_x")
        cy = fraction(crop.get("center_y", 0.5), "crop center_y")
        a,b = map(int,crop["ratio"].split(":"))
        cw,ch = min(w, ht*a/b), min(ht,w*b/a)
        left = min(max(0, w*cx - cw/2), w-cw)
        top = min(max(0, ht*cy - ch/2), ht-ch)
        box = left,top,left+cw-1,top+ch-1
        if not (box[0] <= fx <= box[2] and box[1] <= fy <= box[3]):
            raise ValueError("anchor is outside the proposed crop")
        d.rectangle((0,0,w-1,ht-1),fill=(0,0,0,90))
        d.rectangle(box,fill=(0,0,0,0),outline=(255,212,92,255),width=3)
    silhouette = overlay.get("silhouette", "standing")
    if silhouette not in {"standing", "seated_left", "seated_right"}:
        raise ValueError("unsupported silhouette")
    if style == "figure":
        # The seated profile reaches farther from the feet than the standing outline.
        left_span, right_span = {"standing": (.20, .20), "seated_left": (.08, .36),
                                 "seated_right": (.36, .08)}[silhouette]
        available = min(fy-box[1]-3, (fx-box[0]-3)/left_span, (box[2]-fx-3)/right_span)
        size = min(.23*ht if h is None else h*ht, available)
        if size < max(24, .07*ht):
            style = "anchor"
        else:
            coords = [(-.053,1),(.053,1),(.075,.93),(.067,.85),(.034,.82),
                      (.12,.8),(.18,.56),(.126,.54),(.074,.69),(.098,.44),
                      (.094,.01),(.022,.01),(0,.35),(-.022,.01),(-.094,.01),
                      (-.098,.44),(-.074,.69),(-.126,.54),(-.18,.56),
                      (-.12,.8),(-.034,.82),(-.067,.85),(-.075,.93),(-.053,1)]
            if silhouette.startswith("seated_"):
                # Profile facing image-left. The nearer shoe ends at the anchor.
                coords = [(.24,1),(.33,.98),(.35,.91),(.33,.85),(.28,.82),
                          (.34,.75),(.35,.48),(.33,.39),(.10,.37),(.06,.055),
                          (.04,.015),(-.065,.015),(-.06,.045),(-.015,.07),
                          (.008,.44),(.02,.51),(.22,.54),(.21,.64),(.14,.58),
                          (.045,.56),(.035,.60),(.12,.64),(.19,.77),(.23,.81),
                          (.21,.85),(.17,.87),(.20,.90),(.20,.96),(.24,1)]
                if silhouette == "seated_right":
                    coords = [(-dx, dy) for dx, dy in coords]
            pts = [(fx+dx*size,fy-dy*size) for dx,dy in coords]
            d.polygon(pts, fill=(255,255,255,74))
            dashed(d,pts,5,(10,10,10,225),max(5,size*.034))
            dashed(d,pts,2,(255,255,255,255),max(5,size*.034))
    rr = max(6,min(w,ht)*.027)
    ellipse = (fx-rr,fy-rr*.48,fx+rr,fy+rr*.48)
    d.ellipse(ellipse,outline=(20,20,20,255),width=6)
    d.ellipse(ellipse,outline=(255,225,108,255),width=3)
    if output.resolve() == image.resolve() or output.exists():
        raise ValueError("use a new output path")
    out = Image.alpha_composite(base,layer).convert("RGB")
    with output.open("xb") as f:
        out.save(f, format="PNG")
    return {"status":"rendered","style":style}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("image","plan","out"):
        p.add_argument("--"+key,type=Path,required=True)
    a = p.parse_args()
    try:
        result = render(a.image,a.out,json.loads(a.plan.read_text(encoding="utf-8")))
    except (OSError,ValueError,TypeError) as err:
        print(json.dumps({"status":"error","message":str(err)},ensure_ascii=False))
        return 2
    print(json.dumps(result,ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
