"""主人公（このセーブの持ち主）の名前。作るポケモンの親の名前などに使う。

名前は本名のことがあるので、リポジトリに入れない。手元の games/frlg/data/me.json（git に入れない）に
{"name": "ゲームの主人公の名前"} と書いておくと、それを使う。無ければ DEFAULT。
"""
import json
from pathlib import Path

GAME = Path(__file__).resolve().parents[3]   # games/frlg
PATH = GAME / 'data' / 'me.json'
DEFAULT = 'レッド'


def name():
    try:
        return json.loads(PATH.read_text(encoding='utf-8'))['name']
    except (OSError, ValueError, KeyError):
        return DEFAULT


NAME = name()
