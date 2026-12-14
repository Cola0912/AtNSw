# -*- coding: utf-8 -*-
"""初代レッド戦の実機の録画を、YouTube に上げる動画（1920x1080・h264＋aac）にまとめる。

使い方（リポジトリの一番上から）:
    python games/frlg/scripts/make_red_event_video.py "録画.mp4"

- 入力は OBS で撮った 1280x720・30fps の録画（2026-12-14 04-52-38.mp4、520.5 秒）。
  切る位置・字幕の時刻はこの録画に合わせて手で決めた値。別の録画に使うときは
  下の秒数（src の秒）を見直す。
- 出力は games/frlg/logs/red_event/video/red_event_youtube.mp4（git に入れない）。
  途中のファイルは同じ所の work/ に置く。
- 要る物: ffmpeg（7 以上。フィルタをファイルから読む -/filter_complex を使う）、日本語の字体（既定は Windows の游ゴシック）。
- 構成: 題 → この動画について → しくみ → 起動〜つづきから → 準備（8 倍速＋解説）
  → 出発〜白黒のレッド〜戦闘〜勝利 → 名場面（1/2 スロー）→ 相手の手持ち → まとめ。
- 道具の名前（エディタの名前・番地・ファイル名）は字幕に出さない。
"""
import argparse
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
ap.add_argument("src", help="OBS の録画（mp4）")
ap.add_argument("--out-dir", default=str(ROOT / "games" / "frlg" / "logs" / "red_event" / "video"))
ap.add_argument("--name", default="red_event_youtube.mp4", help="出力のファイル名")
ap.add_argument("--fonts", default="C:/Windows/Fonts", help="YuGothB.ttc・YuGothM.ttc のあるフォルダ")
args = ap.parse_args()

SRC = Path(args.src).resolve().as_posix()
OUT_DIR = Path(args.out_dir).resolve().as_posix()
WORK = f"{OUT_DIR}/work"
os.makedirs(WORK, exist_ok=True)


def _font(name):
    # ffmpeg のフィルタの中では「:」の前に \ を付ける
    return (Path(args.fonts) / name).as_posix().replace(":", "\\:")


FB = _font("YuGothB.ttc")
FM = _font("YuGothM.ttc")
W, H = 1920, 1080
BAND_Y = 972  # ゲーム画面 1728x972 の下に字幕の帯

ENC_V = ["-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
         "-r", "30", "-profile:v", "high"]
ENC_A = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]

_n = [0]


def tfile(text):
    _n[0] += 1
    p = f"{WORK}/t{_n[0]:03d}.txt"
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p.replace(":", "\\:")


def dt(text, x, y, size, font=FB, color="white", enable=None, extra=""):
    s = (f"drawtext=fontfile='{font}':textfile='{tfile(text)}':fontsize={size}:"
         f"fontcolor={color}:x={x}:y={y}")
    if extra:
        s += ":" + extra
    if enable:
        s += f":enable='between(t,{enable[0]},{enable[1]})'"
    return s


def caption(text, a, b, fade=0.25):
    # 帯の中央に字幕。出入りを少しだけ透明度で和らげる
    alpha = (f"alpha='if(lt(t,{a}+{fade}),(t-{a})/{fade},"
             f"if(gt(t,{b}-{fade}),({b}-t)/{fade},1))'")
    return dt(text, "(w-text_w)/2", f"{BAND_Y}+(108-text_h)/2", 46,
              enable=(a, b), extra=alpha)


def run(args, script=None):
    cmd = ["ffmpeg", "-v", "error", "-y"] + args
    if script is not None:
        sp = f"{WORK}/fc{_n[0]:03d}_{len(args)}.txt"
        with open(sp, "w", encoding="utf-8") as f:
            f.write(script)
        i = cmd.index("@FC@")
        cmd[i:i + 1] = ["-/filter_complex", sp]
    print(">>", " ".join(cmd)[:200], flush=True)
    subprocess.run(cmd, check=True)


def game_seg(name, a, b, caps, vfade=(0.4, 0.4), afade=(0.3, 0.4), speed=1.0, vol=1.0, extra_vf=""):
    d = (b - a) / speed
    vf = [f"[0:v]setpts=(PTS-STARTPTS)*{1/speed if speed != 1 else 1}",
          "scale=1728:972:flags=lanczos", f"pad={W}:{H}:96:0:black", "setsar=1", "fps=30"]
    if extra_vf:
        vf.append(extra_vf)
    vf += [caption(t, x, y) for (x, y, t) in caps]
    if vfade[0]:
        vf.append(f"fade=in:st=0:d={vfade[0]}")
    if vfade[1]:
        vf.append(f"fade=out:st={d - vfade[1]:.3f}:d={vfade[1]}")
    af = ["[0:a]aresample=48000", "asetpts=PTS-STARTPTS"]
    if speed != 1:
        sp = speed
        while sp > 2.0001:
            af.append("atempo=2")
            sp /= 2
        af.append(f"atempo={sp}")
    if vol != 1:
        af.append(f"volume={vol}")
    if afade[0]:
        af.append(f"afade=in:st=0:d={afade[0]}")
    if afade[1]:
        af.append(f"afade=out:st={d - afade[1]:.3f}:d={afade[1]}")
    script = ",".join(vf) + "[v];" + ",".join(af) + "[a]"
    out = f"{WORK}/{name}.mp4"
    run(["-ss", str(a), "-to", str(b), "-i", SRC, "@FC@", "-map", "[v]", "-map", "[a]",
         "-t", f"{d:.3f}"] + ENC_V + ENC_A + [out], script)
    return out


def card_seg(name, d, draws, bg=None, bg_filter="", fade=0.5):
    """bg が None なら紺の無地。音は無音。"""
    if bg:
        inputs = ["-loop", "1", "-t", str(d), "-i", bg]
        v0 = f"[0:v]scale={W}:{H}:flags=lanczos,setsar=1,fps=30"
        if bg_filter:
            v0 += "," + bg_filter
    else:
        inputs = ["-f", "lavfi", "-t", str(d), "-i", f"color=c=0x0d1420:s={W}x{H}:r=30"]
        v0 = "[0:v]setsar=1,format=yuv420p"
    inputs += ["-f", "lavfi", "-t", str(d), "-i", "anullsrc=r=48000:cl=stereo"]
    vf = [v0] + draws + [f"fade=in:st=0:d={fade}", f"fade=out:st={d - fade}:d={fade}"]
    script = ",".join(vf) + "[v]"
    out = f"{WORK}/{name}.mp4"
    run(inputs + ["@FC@", "-map", "[v]", "-map", "1:a", "-t", str(d)] + ENC_V + ENC_A + [out], script)
    return out


def grab(t, name, vf=None):
    p = f"{WORK}/{name}.png"
    args = ["-ss", str(t), "-i", SRC, "-frames:v", "1"]
    if vf:
        args += ["-vf", vf]
    run(args + [p])
    return p


def center(text, y, size, font=FB, color="white", enable=None):
    return dt(text, "(w-text_w)/2", y, size, font=font, color=color, enable=enable)


segs = []

# 1. 題（白黒になった自宅2階の静止画を暗くして背景に）
bg_title = grab(396.5, "bg_title", "crop=1080:720:100:0,scale=1620:1080,pad=1920:1080:150:0:black")
segs.append(card_seg("s01_title", 7, [
    center("ポケットモンスター ファイアレッド（Nintendo Switch 実機）", 300, 44, FM, "0xdddddd"),
    center("初代レッド戦", 380, 150),
    center("― 世代を超えた隠しボス ―", 580, 70),
], bg=bg_title, bg_filter="eq=brightness=-0.12:contrast=0.8:saturation=0,boxblur=4:1,drawbox=x=0:y=0:w=iw:h=ih:color=black@0.35:t=fill"))

# 2. この動画について
L = 170
segs.append(card_seg("s02_about", 11, [
    center("この動画について", 170, 72),
    dt("・Switch 版ファイアレッドの実機で動かす、自作の隠しボス戦です", L, 360, 50),
    dt("・主人公の自宅 2 階に、初代ゲームボーイの白黒の姿の", L, 460, 50),
    dt("  レッドが現れ、初代の絵・初代の曲で勝負をしかけてきます", L, 540, 50),
    dt("・こちらはクリア済みのデータ（図鑑 151・バッジ 8）", L, 640, 50),
    center("※ イベントを仕込む準備の場面は 8 倍速で流します", 860, 40, FM, "0xbbbbbb"),
]))

# 2b. しくみ（ざっくり）
L2 = 140
segs.append(card_seg("s02b_how", 20, [
    center("しくみ（ざっくり）", 110, 72),
    dt("・ROM の改造も本体の改造もなし。普通のソフトとセーブデータだけ", L2, 270, 46),
    dt("・「ボックスの名前」を使うバグで、自作の小さなプログラムを動かす", L2, 370, 46),
    dt("・そのプログラムで、イベントの「入口」をゲームに入れる", L2, 470, 46),
    dt("・入口は自宅 2 階に白黒のレッドを置き、話しかけると勝負が始まる", L2, 570, 46),
    dt("・勝つとレッドは消える。レポートの画面を開くと入口は自分で外れ、", L2, 670, 46),
    dt("  セーブは壊れない", L2, 745, 46),
    dt("・操作はすべて PC から自動（コントローラーの信号を PC から送っている）", L2, 845, 46),
], fade=0.6))

# 3. 起動〜タイトル〜つづきから（src 9.5〜39.5）。無音のあらすじは途中で詰める
segs.append(game_seg("s03_boot", 9.5, 39.5, [
    (1.0, 14.5, "Nintendo Switch Online のファイアレッド（実機・ROM 無改造）"),
    (15.5, 19.5, "タイトル画面"),
    (20.5, 26.0, "つづきから ― しゅじんこう「レッド」 図鑑 151 匹・バッジ 8 個"),
    (26.5, 29.7, "前回までの あらすじ"),
], vfade=(0.4, 0.3), afade=(0.3, 0.3)))
segs.append(game_seg("s03b_center", 48.8, 53.5, [
    (0.2, 4.4, "トキワシティの ポケモンセンターから再開"),
], vfade=(0.3, 0.0), afade=(0.2, 0.3)))

# 4. 準備（8 倍速＋解説）src 53.5〜340
a = 53.5
r = lambda x: round((x - a) / 8, 2)
badge = dt("▶▶ 8 倍速", "w-text_w-28", 34, 40, color="0xffd24a")
segs.append(game_seg("s04_prep", a, 340.0, [
    (0.3, r(84.5), "ここから準備（8 倍速）。ポケモンセンターのパソコンを使う"),
    (r(86), r(132), "「ボックスの名前」を使うバグで、自作の小さなプログラムを動かす"),
    (r(134), r(173.5), "オーキドの評価の文が何度も出るのは、バグを起こすため"),
    (r(176), r(250), "色の点だらけの画面は、自作の書き込み用の画面"),
    (r(252), r(327), "ここで、自宅 2 階に出すイベントの「入口」を書き込んでいる"),
], speed=8.0, vol=0.35, vfade=(0.0, 0.0), afade=(0.3, 0.3), extra_vf=badge))

# 5. 出発〜自宅2階〜モノクロ〜戦闘〜勝利〜消える（src 340〜514）
a = 340.0
r = lambda s: round(s - a, 2)
segs.append(game_seg("s05_event", a, 514.0, [
    (0.4, 6.0, "準備完了。ポケモンセンターを出発"),
    (r(355), r(369), "ミュウの「そらをとぶ」で マサラタウンへ"),
    (r(371.5), r(378.5), "主人公の家へ。2 階に上がると……"),
    (r(379), r(386.5), "テレビの前に、白黒の“初代の姿”のレッドが立っている"),
    (r(387), r(392.8), "話しかけると……"),
    (r(393), r(398.8), "テレビが光り、世界がモノクロに変わる"),
    (r(399.2), r(402.3), "隠しボス「モノクロの レッド」との勝負"),
    (r(402.5), r(410), "1 匹目 ピカチュウ Lv81 ― 相手の絵はすべて初代の白黒"),
    (r(410.5), r(418), "こちらは 色違いのミュウ Lv100"),
    (r(418.5), r(426), "2 匹目 ラプラス Lv73"),
    (r(426.5), r(435.5), "戦闘の曲は初代の「最後のライバル戦」（ゲームボーイの音）"),
    (r(436), r(444), "3 匹目 カメックス Lv77"),
    (r(451), r(459), "4 匹目 カビゴン Lv75"),
    (r(468), r(476), "5 匹目 リザードン Lv77"),
    (r(483), r(491), "6 匹目 フシギバナ Lv77"),
    (r(497), r(499.5), "勝利！ 勝利の曲も初代"),
    (r(503.5), r(508), "勝つと、レッドは消え……"),
    (r(508.5), r(513.6), "残ったのはファミコンだけ（入口はレポートの画面で自分で外れる）"),
], vfade=(0.0, 0.8), afade=(0.4, 1.2)))

# 6. 名場面をもう一度（1/2 スロー）
a = 386.0
r = lambda s: round((s - a) * 2, 2)
segs.append(game_seg("s06_replay", a, 399.5, [
    (0.5, r(393), "名場面をもう一度（1/2 スロー）"),
    (r(393), r(399.4), "モノクロに変わる瞬間"),
], speed=0.5, vol=0.8, vfade=(0.6, 0.6), afade=(0.5, 0.8)))

# 7. 相手の手持ち（初代の白黒の絵）
mons = [(404.6, "ピカチュウ", 81), (421, "ラプラス", 73), (438, "カメックス", 77),
        (453, "カビゴン", 75), (471.5, "リザードン", 77), (485, "フシギバナ", 77)]
sprites = []
for i, (t, nm, lv) in enumerate(mons):
    sprites.append(grab(t, f"mon{i}", "crop=360:300:712:18"))
# 3x2 の並びを 1 枚にする
grid = f"{WORK}/grid.png"
inp = []
for p in sprites:
    inp += ["-i", p]
fc = ";".join(f"[{i}:v]scale=432:360:flags=neighbor,pad=452:440:10:10:0x0d1420[m{i}]" for i in range(6))
fc += ";" + "".join(f"[m{i}]" for i in range(6)) + "xstack=inputs=6:layout=0_0|w0_0|w0+w1_0|0_h0|w0_h0|w0+w1_h0[g]"
run(inp + ["-filter_complex", fc, "-map", "[g]", "-frames:v", "1", grid])
gx = (W - 452 * 3) // 2
gy = 160
draws = [center("「モノクロの レッド」の手持ち ― 初代の白黒の絵", 70, 60)]
# 静止画の上に名前
for i, (t, nm, lv) in enumerate(mons):
    cx = gx + (i % 3) * 452 + 226
    cy = gy + (i // 3) * 440 + 380
    draws.append(dt(f"{nm}  Lv{lv}", f"{cx}-text_w/2", cy, 40))
gcard_inputs = grid
# grid を紺の地に重ねる
script_bg = f"color=c=0x0d1420:s={W}x{H}:r=30:d=12[bg];[0:v]fps=30[gr];[bg][gr]overlay={gx}:{gy}:shortest=1"
out7 = f"{WORK}/s07_party.mp4"
vf = script_bg + "," + ",".join(draws) + ",fade=in:st=0:d=0.5,fade=out:st=11.5:d=0.5,format=yuv420p[v]"
run(["-loop", "1", "-t", "12", "-i", grid, "-f", "lavfi", "-t", "12", "-i", "anullsrc=r=48000:cl=stereo",
     "@FC@", "-map", "[v]", "-map", "1:a", "-t", "12"] + ENC_V + ENC_A + [out7], vf)
segs.append(out7)

# 8. まとめ
bg_end = grab(512.0, "bg_end")
segs.append(card_seg("s08_outro", 16, [
    center("まとめ", 130, 76),
    dt("・ROM も本体も改造なし、Switch の実機で動く自作の隠しボス", 200, 280, 48),
    dt("・「ボックスの名前」のバグで、イベントの入口をゲームに入れる", 200, 370, 48),
    dt("・白黒の“初代の姿”のレッドが、主人公の部屋に現れる", 200, 460, 48),
    dt("・相手の 6 匹は初代の絵、戦闘と勝利の曲も初代の音", 200, 550, 48),
    dt("・勝つとレッドは消え、入口も外れてセーブはそのまま", 200, 640, 48),
    center("ご視聴ありがとうございました", 830, 64),
], bg=bg_end, bg_filter="eq=brightness=-0.38:saturation=0.3,boxblur=6:1", fade=0.8))

# つなぐ
lst = f"{WORK}/list.txt"
with open(lst, "w", encoding="utf-8") as f:
    for s in segs:
        f.write(f"file '{s}'\n")
final = f"{OUT_DIR}/{args.name}"
run(["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", "-movflags", "+faststart", final])
print("DONE", final)
