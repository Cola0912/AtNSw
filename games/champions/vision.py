"""Recognize recorded Switch screens locally and run verified controller steps."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import re
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib/autonsw"))
from capture import Capture
from pabb2 import BTN, PABotBase2

CACHE = ROOT / "work/champions_vision"
LATEST = CACHE / "latest.png"
SIZE = (960, 540)


def signature(frame, rect):
    x, y, w, h = rect
    return cv2.resize(frame[y:y+h, x:x+w], (48, 24), interpolation=cv2.INTER_AREA)


def identify(frame, screens):
    hits = []
    for name, checks in screens.items():
        if all(np.mean(cv2.absdiff(signature(frame, rect), reference)) < 10
               for rect, reference in checks):
            hits.append(name)
    return hits[0] if len(hits) == 1 else "unknown"


def load_screens():
    screens = {}
    for path in CACHE.glob("*.screen.json"):
        data = json.loads(path.read_text())
        screens[data["name"]] = [(row["rect"], np.array(row["signature"], dtype=np.uint8))
                                 for row in data["checks"]]
    return screens


def remember(name, file, regions):
    if not re.fullmatch(r"[a-z0-9_-]+", name):
        raise ValueError("Invalid screen name")
    frame = cv2.imread(str(file))
    if frame is None:
        raise ValueError(f"Cannot open {file}")
    frame = cv2.resize(frame, SIZE)
    checks = []
    for region in regions:
        x, y, w, h = map(int, region.split(","))
        if min(x,y)<0 or min(w,h)<1 or x+w>960 or y+h>540:
            raise ValueError("Invalid rectangle in 960x540 coordinates")
        rect = [x,y,w,h]
        checks.append(dict(rect=rect, signature=signature(frame,rect).tolist()))
    dest = CACHE / (name+".screen.json")
    dest.write_text(json.dumps(dict(name=name,checks=checks),separators=(",",":")))
    print(name)


def observe(camera, screens, expected=None, timeout=4):
    last, streak = None, 0
    deadline = time.monotonic()+timeout
    while True:
        frame = cv2.resize(camera.frame(), SIZE)
        found = identify(frame, screens)
        streak = streak+1 if found==last else 1
        last = found
        if streak>=3 and (expected is None or found==expected):
            break
        if time.monotonic()>=deadline:
            break
        time.sleep(.13)
    cv2.imwrite(str(LATEST),frame)
    if expected is not None and (last!=expected or streak<3):
        raise RuntimeError(f"Expected {expected}, saw {last}; inspect {LATEST}")
    return last


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="cmd",required=True)
    sub.add_parser("observe")
    wait=sub.add_parser("wait-change",help="Poll a known screen locally until it changes")
    wait.add_argument("screen")
    wait.add_argument("--seconds",type=int,default=60)
    add=sub.add_parser("remember")
    add.add_argument("name")
    add.add_argument("file",type=Path)
    add.add_argument("regions",nargs="+")
    teach=sub.add_parser("teach",help="Save a demonstrated transition for reuse")
    teach.add_argument("name")
    teach.add_argument("before")
    teach.add_argument("after")
    teach.add_argument("buttons",nargs="+",choices=BTN)
    run=sub.add_parser("run")
    run.add_argument("steps",nargs="+",help="step names from vision_steps.json")
    CACHE.mkdir(parents=True,exist_ok=True)
    args=parser.parse_args()
    if args.cmd=="remember":
        return remember(args.name,args.file,args.regions)
    screens=load_screens()
    recipe=CACHE/"steps.json"
    steps=json.loads(recipe.read_text()) if recipe.exists() else {}
    if args.cmd=="teach":
        if args.before==args.after or not {args.before,args.after}<=screens.keys():
            raise ValueError("Capture the distinct before and after screens first")
        steps[args.name]=[args.before,args.buttons,args.after]
        recipe.write_text(json.dumps(steps,indent=2))
        print(args.name)
        return
    with ExitStack() as stack:
        camera=Capture()
        stack.callback(camera.close)
        if args.cmd=="observe":
            print(observe(camera,screens))
            return
        if args.cmd=="wait-change":
            if args.screen not in screens or args.seconds<=0:
                raise ValueError("Expected known screen and positive timeout")
            deadline=time.monotonic()+args.seconds
            while True:
                state=observe(camera,screens)
                if state!=args.screen or time.monotonic()>=deadline:
                    print(state)
                    return
                time.sleep(.7)
        device=None
        for name in args.steps:
            before,buttons,after=steps[name]
            if before==after or before not in screens or after not in screens or not all(k in BTN for k in buttons):
                raise ValueError(f"Missing distinct known screens or invalid buttons for {name}")
            observe(camera,screens,before)
            if device is None:
                device=PABotBase2("COM4",log=lambda *_:None)
                stack.callback(device.close)
                device.open()
                if not device.wait_connected(8):
                    raise RuntimeError("Controller not ready")
                observe(camera,screens,before)
            device.press(*buttons,ms=80,release_ms=250)
            if not device.wait_all(3):
                raise RuntimeError("Controller input not acknowledged")
            observe(camera,screens,after,20)
            print(name,after)


if __name__=="__main__":
    main()
