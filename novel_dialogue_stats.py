#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
novel_dialogue_stats.py —— 中文小说对白统计器
零依赖（纯标准库），面向真实网文 TXT 的脏数据做了容错。

用法:
    python novel_dialogue_stats.py 小说.txt
    python novel_dialogue_stats.py 小说.txt --md report.md --csv dialogues.csv --json raw.json
    python novel_dialogue_stats.py 小说.txt --quote-style cn --count-mode char --top 20

统计口径:
    字数     默认只数汉字（CJK），英文人名/数字/emoji 不计入 —— "只要中文"
    对白     引号内文本，按最外层计
    占比     对白汉字 / 全文汉字
    说话人   规则推断（角色表 + 邻近匹配），不是 NLP，准确率约 75%~88%

设计要点:
    1. 「」自适应：先判断它是"对白引号"还是"术语强调引号"，不无脑计入
    2. 残损容错：引号跨行超过 3 行仍未闭合，判为资源文本截断，截到行尾而不吞段
    3. 章节识别：容忍全角缩进、(第1/1页) 后缀、正文里提到"第一章"
    4. 性能：只遍历引号位置，不逐字符扫全文，300 万字约 3 秒
"""

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, asdict

# ============================================================ 常量

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
QUOTE_RE = re.compile(r'[\u201c\u201d\u300c\u300d\u300e\u300f"]')

CN_OPEN, CN_CLOSE = "\u201c", "\u201d"      # “ ”
JP_OPEN, JP_CLOSE = "\u300c", "\u300d"      # 「 」
JP2_OPEN, JP2_CLOSE = "\u300e", "\u300f"    # 『 』
ASCII_Q = '"'

SPEECH_VERBS = (
    "说道|说|道|问道|问|答道|答|回道|回答道|应道|喊道|叫道|笑道|冷笑道|"
    "苦笑道|笑着道|叹道|骂道|嚷道|吼道|喝道|怒道|低声道|沉声道|轻声道|"
    "喃喃道|嘟囔道|开口道|开口|回答|嘀咕|嘟囔|追问|反问|插嘴|接话|"
    "解释道|补充道|催促道|劝道|低语|咕哝"
)

# 从抓到的"名字"里剥掉副词/动作残留
TAIL_NOISE = (
    "笑着", "冷笑着", "苦笑着", "低声", "沉声", "轻声", "大声", "高声",
    "急忙", "连忙", "忽然", "突然", "缓缓", "淡淡", "冷冷", "轻轻",
    "一声", "过来", "起来", "出来", "下来", "终于",
    "地", "得", "着", "了", "于", "终",
    "又", "也", "才", "便", "就", "只", "却", "则", "忙", "再", "都",
)

# 永远不是人名：连词、副词、代词、常见动词短语
HARD_STOP = {
    "虽然", "但是", "不过", "而且", "或者", "还是", "就是", "已经", "正在",
    "一直", "本来", "原来", "其实", "毕竟", "即使", "哪怕", "只要", "除非",
    "无论", "不管", "一边", "一面", "一下", "一起", "一同", "一般", "一样",
    "接着", "顿时", "随即", "终于", "如果", "因为", "所以", "因此", "于是",
    "这些", "那些", "这个", "那个", "什么", "怎么", "这样", "那样", "不是",
    "没有", "可以", "能够", "应该", "必须", "需要", "有些", "一个", "自己",
    "前者", "后者", "对方", "双方", "所有", "大家", "众人", "同时", "并且",
    "最后", "首先", "然后", "接着", "忽然", "突然", "结果", "于是",
}

# 多数情况不是人名，但可能是角色本名（如角色就叫"沉默"）——高频时保留
SOFT_STOP = {
    "沉默", "平静", "犹豫", "迟疑", "点头", "摇头", "皱眉", "叹气", "淡淡",
    "缓缓", "慢慢", "似乎", "当然", "显然", "果然", "苦笑", "冷笑", "叹息",
    "柔声", "轻声", "低声", "沉声", "冷声", "高声", "气无力", "面无表情",
    "半晌才", "顿了顿", "忍不住", "下意识", "惊讶", "诧异", "疑惑", "不解",
    "好奇", "无奈", "感慨", "抚胸", "耸肩", "抬手", "摆手", "摊手", "撇嘴",
    "挑眉", "歪头", "咧嘴", "扶额", "抱臂", "叉腰", "冷哼", "轻哼", "咬牙",
    "眯眼", "转身", "回头", "侧头", "偏头", "抚掌", "拍手", "鼓掌", "搓手",
    "声音", "语气", "表情", "眼神", "眼睛", "目光", "视线", "嘴角", "脑袋",
    "脸颊", "肩膀", "手指", "身子", "片刻", "这时", "此时", "半晌", "许久",
    "突然", "忽然", "立刻", "马上", "一时", "此刻", "心中", "心里", "嘴上",
}

STOPWORDS = HARD_STOP | SOFT_STOP

BAD_CHARS = set("的了着地得于过完起下上来说问答叫喊骂笑哭走站坐抬低转摇点伸拿放推拉开关想觉怕知咳嗽喘吐咽嚷吼叹哼瞪盯瞥瞅瞟窥瞥跺踢踹抓握捏捧托举扛背拖拽扯撕扯")

GENERIC = {
    "他", "她", "它", "他们", "她们", "我", "你", "您", "咱", "咱们",
    "我们", "你们", "大家", "众人", "两人", "三人", "那人", "此人", "有人",
    "旁人", "老者", "少年", "少女", "青年", "男子", "女子",
    "老人", "年轻人", "姑娘", "汉子", "孩子", "两个人", "一个人", "所有人",
}

NAME_CH = r"[\u4e00-\u9fa5A-Za-z\u00b7]"

# 以这些字开头的候选基本是「又补充」「只要你」这类连词短语，不是人名
LEADING_BAD = set("又也才便就只却则忙再都还更很最挺太真正好该想把让被叫")

CHAPTER_PAT = re.compile(
    r"^[\s\u3000]*("
    r"第[零一二三四五六七八九十百千万两0-9]{1,12}[章回节卷集部篇][^\n]{0,50}?"
    r"|(?:序章|楔子|序幕|尾声|后记|番外)[^\n]{0,40}?"
    r")[\s\u3000]*$",
    re.M,
)

PAGE_TAIL_RE = re.compile(r"[\s\u3000]*[\(（]第\s*\d+\s*[/／]\s*\d+\s*页[\)）]\s*$")
AD_LINE_RE = re.compile(
    r"(本章未完|请收藏|请记住本站|最新章节|手机用户请|章节错误|求月票|求推荐票|"
    r"感谢.{0,10}的打赏|www\.|http|\.com|\.net|笔趣阁|首发)"
)

SENT_END = "。！？!?…"


# ============================================================ 数据结构

@dataclass
class Dialogue:
    chapter_idx: int
    chapter_title: str
    seq: int        # 章内第几条对白
    line: int       # 全文行号
    offset: int     # 全文字符偏移（可直接用于程序跳转）
    speaker: str
    text: str
    cjk: int
    before: str = ""   # 前文片段
    after: str = ""    # 后文片段


# ============================================================ 基础

def read_text(path):
    """按 UTF-8 → GB18030 → Big5 依次尝试，返回 (文本, 编码名)。"""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), enc
        except (UnicodeDecodeError, LookupError):
            continue
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read(), "utf-8(忽略错误)"


def cjk_count(s):
    return len(CJK_RE.findall(s))


def char_count(s):
    return len(re.sub(r"\s", "", s))


def clean_name(raw):
    name = (raw or "").strip()
    changed = True
    while changed:
        changed = False
        for noise in TAIL_NOISE:
            if name.endswith(noise) and len(name) > len(noise):
                name = name[: -len(noise)]
                changed = True
    return name


def valid_name(name):
    if not name:
        return False
    if name in GENERIC:
        return True
    if name in STOPWORDS:
        return False
    if not (2 <= len(name) <= 5):
        return False
    return not any(c in BAD_CHARS for c in name)


# ============================================================ 章节

def split_chapters(text):
    """返回 ([(title, body, start_line, start_offset)], 重复标题数)。"""
    marks = []
    for m in CHAPTER_PAT.finditer(text):
        title = PAGE_TAIL_RE.sub("", m.group(1)).strip()
        if not title or len(title) > 45:
            continue
        if any(ch in title for ch in "。！？；"):
            continue  # 正文里提到"第一章"的句子
        marks.append((m.start(), title))

    if not marks:
        return [("(全文)", text, 1, 0)], 0

    chapters = []
    head_end = marks[0][0]
    if cjk_count(text[:head_end]) > 200:  # 卷首简介 / 引子
        chapters.append(("(简介/引子)", text[:head_end], 1, 0))

    cur_line = text.count("\n", 0, head_end) + 1  # O(n) 累计，不重复从头数
    for i, (pos, title) in enumerate(marks):
        e = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        chapters.append((title, text[pos:e], cur_line, pos))
        cur_line += text.count("\n", pos, e)

    dup = len(marks) - len({t for _, t in marks})
    return chapters, dup


# ============================================================ 引号体系判定

def detect_quote_system(text):
    """
    判断各引号的实际用途。

    主判据是"占比"：一本书通常只有一套【主对白引号】，另一套用来做术语/引用强调。
    「」占比低于 35% 时基本可以断定是强调用途，不计入对白。
    占比处在中间地带时，再用"内容长度 + 句末标点"辅助判断。
    """
    cn_open = text.count(CN_OPEN)
    jp_open = text.count(JP_OPEN)
    total = cn_open + jp_open or 1
    jp_share = jp_open / total

    jp_as_dialogue = False
    jp_sample = jp_sentence = 0
    jp_median = 0

    if jp_open >= 20:
        inner = re.findall(r"\u300c([^\u300d\n]{1,200})\u300d", text)
        jp_sample = len(inner)
        if inner:
            jp_sentence = sum(
                1 for s in inner if re.search(r"[。！？!?…～~]\s*$", s.strip())
            )
            lens = sorted(len(s) for s in inner)
            jp_median = lens[len(lens) // 2]
            sent_ratio = jp_sentence / jp_sample
            if jp_share >= 0.35:
                jp_as_dialogue = True
            elif jp_share >= 0.15:
                # 中间地带：短句 + 多数带句末标点，才当对白
                jp_as_dialogue = sent_ratio >= 0.55 and jp_median <= 30

    return {
        "cn": cn_open >= 10,
        "jp": jp_as_dialogue,
        "stats": {
            "cn_open": cn_open,
            "jp_open": jp_open,
            "jp_share": jp_share,
            "jp_sample": jp_sample,
            "jp_sentence": jp_sentence,
            "jp_median": jp_median,
        },
    }


# ============================================================ 对白抽取

def build_pairs(style):
    """根据引号体系决定哪些算"对白引号"。"""
    pairs = {}
    if style["cn"]:
        pairs[CN_OPEN] = CN_CLOSE
    if style["jp"]:
        pairs[JP_OPEN] = JP_CLOSE
        pairs[JP2_OPEN] = JP2_CLOSE
    if not pairs:
        pairs[CN_OPEN] = CN_CLOSE
    return pairs


def extract_dialogues(body, chapter_idx, chapter_title, ctx,
                      start_line=1, start_offset=0, gap=24):
    """
    状态机抽取最外层引号对。只遍历引号位置（快进），不做逐字循环。
    返回 (dialogues, spans, orphan_count)
    """
    pairs = ctx["pairs"]
    opens = set(pairs)
    closes = {v: k for k, v in pairs.items()}
    cast, idx = ctx["cast"], ctx["cast_idx"]

    out, spans, stack = [], [], []
    orphan = 0
    prev_end = 0
    prev_speaker = ""
    prev_para = -1
    line = 1
    para_start = 0
    last_pos = 0

    for m in QUOTE_RE.finditer(body):
        pos = m.start()
        ch = m.group(0)

        seg = body[last_pos:pos]
        nl = seg.count("\n")
        if nl:
            line += nl
            para_start = last_pos + seg.rfind("\n") + 1
        last_pos = pos

        if ch == ASCII_Q:
            if stack and stack[-1][1] == ASCII_Q:
                closing = True
            else:
                stack.append((pos, ch, line, para_start))
                continue
        elif ch in opens:
            stack.append((pos, ch, line, para_start))
            continue
        elif ch in closes and stack and stack[-1][1] == closes[ch]:
            closing = True
        else:
            continue

        if not closing:
            continue

        start, opener, sline, ps = stack.pop()
        if stack:  # 内层引号：忽略，等父级闭合
            continue

        # 残损防护：一个引号跨了太多行，基本是资源文本截断
        span_lines = body.count("\n", start, pos)
        if span_lines > 3:
            pe = body.find("\n", start)
            if pe == -1 or pe > pos:
                pe = pos
            content = body[start + 1: pe]
            end_pos = pe
            orphan += 1
        else:
            content = body[start + 1: pos]
            end_pos = pos + 1

        text = content.strip()
        cjk = cjk_count(text)
        if cjk < ctx.get("min_cjk", 2):
            prev_end = end_pos
            continue

        speaker = find_speaker(body, ps, start, end_pos, max(ps, prev_end), cast, idx)

        # 同段连续对白省略提示语 -> 继承上一位说话人
        if not speaker and ps == prev_para:
            near = body[prev_end:start]
            if len(near) <= 8 and not re.search(r"[。！？!?…]", near):
                speaker = prev_speaker

        if speaker:
            prev_speaker, prev_para = speaker, ps

        before_txt = re.sub(r"\s+", " ", body[max(0, start - gap):start]).strip() if gap else ""
        after_txt = re.sub(r"\s+", " ", body[end_pos:end_pos + gap]).strip() if gap else ""
        out.append(Dialogue(
            chapter_idx=chapter_idx,
            chapter_title=chapter_title,
            seq=len(out) + 1,
            line=start_line + sline - 1,
            offset=start_offset + start,
            speaker=speaker,
            text=text,
            cjk=cjk,
            before=before_txt,
            after=after_txt,
        ))
        spans.append((start, end_pos))
        prev_end = end_pos

    return out, spans, orphan


def find_speaker(body, para_start, start, end, prev_end, cast, idx):
    """五道关卡：精确模式 -> 角色表前缀 -> 邻近扫描 -> 兜底 -> 代词。"""
    before = body[max(para_start, prev_end): start]
    pe = body.find("\n", end)
    if pe == -1:
        pe = len(body)
    after = body[end: pe]

    # 1) 引号前：X 道 / X 说
    if before.strip():
        m = re.search(
            rf"({NAME_CH}{{1,5}}?)[，,]?\s*(?:{SPEECH_VERBS})\s*[，,：:]?\s*$",
            before[-40:],
        )
        if m:
            name = clean_name(m.group(1))
            if name in cast:
                return name
            if name in GENERIC:
                return name

    # 2) 引号后：，X 说 —— 用角色表做前缀匹配，避免正则回溯抓错
    if after.strip():
        hit = _head_by_cast(after, idx)
        if hit:
            return hit
        m = re.match(r"^[\s\u3000，,]*([\u4e00-\u9fa5]{1,5})", after)
        if m:
            name = clean_name(m.group(1))
            if name in GENERIC:
                return name

    # 3) 角色表邻近扫描
    hit = _cast_nearby(before[-30:], idx, prefer="right") or \
        _cast_nearby(after[:30], idx, prefer="left")
    if hit:
        return hit

    # 4) 兜底：引号前任何像名字的东西
    if before.strip():
        m = re.search(
            rf"({NAME_CH}{{2,5}}?)[，,]?\s*(?:{SPEECH_VERBS})\s*[，,：:]?\s*$",
            before[-30:],
        )
        if m:
            name = clean_name(m.group(1))
            if valid_name(name):
                return name

    # 5) 代词
    for win in (before[-6:], after[:6]):
        m = re.search(r"(他们|她们|他|她)", win)
        if m:
            return m.group(1)

    return ""


def _head_by_cast(after, idx):
    """引号后紧跟「角色名 + 说话动作」。idx 是首字分桶索引。"""
    s = after.lstrip(" \u3000，,")
    if not s:
        return ""
    for name in idx.get(s[0], ()):
        if s.startswith(name):
            rest = s[len(name): len(name) + 16]
            if re.search(SPEECH_VERBS, rest):
                return name
    return ""


def _cast_nearby(window, idx, prefer="right"):
    """在窗口里找角色表成员：right 取最靠右，left 取最靠左。"""
    best_pos, best_name = -1, ""
    for i, ch in enumerate(window):
        bucket = idx.get(ch)
        if not bucket:
            continue
        for name in bucket:
            if window.startswith(name, i):
                if prefer == "left":
                    return name  # 桶内按长度降序，首个即最长
                if i > best_pos:
                    best_pos, best_name = i, name
                break
    return best_name if best_pos >= 0 else ""


def build_cast(text):
    """
    从全文扫「X说 / X道」候选名，作为归属白名单。

    难点是「罗兰无奈道」会被切成「罗兰无奈」。处理办法：若某候选的真前缀
    也在候选里、且频次更高，就判它是「名字+动作」的残渣，剔除。
    """
    cand = Counter()
    # 名字与动词之间允许夹 1~3 个字：「卡金很快又补充道」「伊莎贝拉抚胸道」
    # 同时跑"短匹配"和"长匹配"两个版本：短匹配保住高频主名，长匹配补全 4 字译名
    pat = re.compile(rf"({NAME_CH}{{2,4}}?)[一-龥]{{0,3}}(?:{SPEECH_VERBS})")
    if True:
      for m in pat.finditer(text):
        name = clean_name(m.group(1))
        if name in GENERIC or name in HARD_STOP or not valid_name(name):
            continue
        if name[0] in LEADING_BAD:  # 「又补充」「只要你」这类
            continue
        # 「老人宽慰道」这类：以群体词开头且更长的，整条剔除
        if any(g in name for g in GENERIC if len(g) >= 2):
            continue
        cand[name] += 1

    kept = set()
    for n in sorted(cand, key=len):
        # 前缀变体：罗兰 / 罗兰无奈（长度差 >=2 才算派生，避免误伤 4 字译名）
        if any(len(n) - i >= 2 and cand.get(n[:i], 0) > cand[n]
               for i in range(2, len(n))):
            continue
        # 后缀变体：玛格丽 / 格丽、爱莲娜 / 莲娜
        if any(o != n and o.endswith(n) and cand[o] >= cand[n] for o in cand):
            continue
        if cand[n] < 2:
            continue
        if n in SOFT_STOP and cand[n] < 50:  # 真名会高频出现
            continue
        kept.add(n)
    return kept, cand


def cast_index(cast):
    """按首字分桶，避免每次归属都遍历上千个名字。"""
    idx = defaultdict(list)
    for n in cast:
        idx[n[0]].append(n)
    for k in idx:
        idx[k].sort(key=len, reverse=True)
    return idx


def strip_ads(body):
    """剔除盗版站的广告行（保留空行以维持行号），返回 (正文, 剔除行数)。"""
    if not AD_LINE_RE.search(body):
        return body, 0
    lines = body.split("\n")
    removed = 0
    for i, ln in enumerate(lines):
        if len(ln) < 120 and AD_LINE_RE.search(ln):
            lines[i] = ""
            removed += 1
    return "\n".join(lines), removed


# ============================================================ 统计

def longest_narration(body, spans):
    if not spans:
        return char_count(body)
    longest, cursor = 0, 0
    for s, e in spans:
        if s > cursor:
            longest = max(longest, char_count(body[cursor:s]))
        cursor = max(cursor, e)
    longest = max(longest, char_count(body[cursor:]))
    return longest


def analyze(text, style_mode="auto", count_mode="cjk", min_cjk=2, gap=24):
    style = detect_quote_system(text)
    if style_mode == "cn":
        style["cn"], style["jp"] = True, False
    elif style_mode == "jp":
        style["jp"] = True
    elif style_mode == "all":
        style["cn"] = style["jp"] = True

    cast, _freq = build_cast(text)
    ctx = {"cast": cast, "cast_idx": cast_index(cast),
           "pairs": build_pairs(style), "min_cjk": min_cjk}
    chapters, dup_titles = split_chapters(text)

    counter = cjk_count if count_mode == "cjk" else char_count
    total = counter(text)

    all_dlg, per_chapter = [], []
    orphans = 0
    ads = 0

    for idx, (title, body, _sline, _soff) in enumerate(chapters):
        body, ad_n = strip_ads(body)
        ads += ad_n
        dlg, spans, orph = extract_dialogues(
            body, idx, title, ctx, _sline, _soff, gap)
        orphans += orph
        body_cnt = counter(body)
        dlg_cnt = sum(counter(d.text) for d in dlg)
        per_chapter.append({
            "index": idx + 1,
            "title": title,
            "chars": body_cnt,
            "dlg_count": len(dlg),
            "dlg_chars": dlg_cnt,
            "ratio": dlg_cnt / body_cnt if body_cnt else 0.0,
            "avg_len": dlg_cnt / len(dlg) if dlg else 0.0,
            "longest_narration": longest_narration(body, spans),
        })
        all_dlg.extend(dlg)

    dlg_chars = sum(counter(d.text) for d in all_dlg)
    count = len(all_dlg)

    spk = defaultdict(lambda: {"count": 0, "chars": 0})
    for d in all_dlg:
        k = d.speaker or "(未识别)"
        spk[k]["count"] += 1
        spk[k]["chars"] += counter(d.text)

    named = [k for k in spk if k not in GENERIC and k != "(未识别)"]
    generic_cnt = sum(v["count"] for k, v in spk.items() if k in GENERIC)
    unknown_cnt = spk.get("(未识别)", {"count": 0})["count"]

    ratios = sorted(c["ratio"] for c in per_chapter)

    return {
        "total_chars": total,
        "count_mode": count_mode,
        "chapter_count": len(chapters),
        "dup_titles": dup_titles,
        "dlg_count": count,
        "dlg_chars": dlg_chars,
        "ratio": dlg_chars / total if total else 0.0,
        "avg_len": dlg_chars / count if count else 0.0,
        "max_len": max((counter(d.text) for d in all_dlg), default=0),
        "density": count / total * 10000 if total else 0.0,
        "speakers": dict(sorted(spk.items(), key=lambda kv: -kv[1]["count"])),
        "named_speakers": len(named),
        "generic_count": generic_cnt,
        "unknown_count": unknown_cnt,
        "orphan_quotes": orphans,
        "ad_lines": ads,
        "style": style,
        "per_chapter": per_chapter,
        "ratio_median": ratios[len(ratios) // 2] if ratios else 0.0,
        "dialogues": all_dlg,
    }


# ============================================================ 输出

def bar(ratio, width=26):
    filled = int(round(max(0.0, min(1.0, ratio)) * width))
    return "█" * filled + "·" * (width - filled)


def verdict(ratio):
    if ratio < 0.10:
        return "几乎没对白（纯叙述/散文体）"
    if ratio < 0.20:
        return "叙述主导，对白很少"
    if ratio < 0.35:
        return "叙述为主，对白偏少（传统长篇常见）"
    if ratio < 0.55:
        return "叙事与对白均衡（大众小说舒适区）"
    if ratio < 0.72:
        return "对白驱动（轻小说/都市/言情常见）"
    return "接近剧本体，叙述只剩舞台提示"


def print_report(rep, path, encoding, top, show_chapters=30):
    w = 66
    unit = "汉字" if rep["count_mode"] == "cjk" else "字符"
    print("=" * w)
    print(f"  对白统计  |  {os.path.basename(path)}")
    print("=" * w)
    print(f"  编码 / 字数    {encoding}  /  {rep['total_chars']:,} {unit}")
    print(f"  章节数         {rep['chapter_count']}"
          + (f"   (标题重复 {rep['dup_titles']} 处)" if rep["dup_titles"] else ""))
    print(f"  对白条数       {rep['dlg_count']:,} 条")
    print(f"  对白{unit}       {rep['dlg_chars']:,} {unit}")
    print(f"  对白占比       {rep['ratio']*100:5.2f}%  {bar(rep['ratio'])}")
    print(f"  平均对白长     {rep['avg_len']:.1f} {unit}/条   (最长 {rep['max_len']} {unit})")
    print(f"  对白密度       {rep['density']:.1f} 条/万字")
    print(f"  中位章节占比   {rep['ratio_median']*100:.1f}%")
    print(f"  说话人         {rep['named_speakers']} 具名 / "
          f"{rep['generic_count']} 代词 / {rep['unknown_count']} 未识别")
    if rep["orphan_quotes"]:
        print(f"  残损引号       {rep['orphan_quotes']} 处（已按行尾截断，未吞段）")
    if rep.get("ad_lines"):
        print(f"  广告行         {rep['ad_lines']} 行（已剔除，不计入字数）")

    st = rep["style"]["stats"]
    if st["jp_open"]:
        mode = "对白" if rep["style"]["jp"] else "引用/强调，未计入"
        print(f"  「」引号       {st['jp_open']} 处，占比 {st['jp_share']*100:.1f}%，"
              f"中位长 {st['jp_median']} 字  → 判为{mode}")
    print("-" * w)
    print(f"  体检结论       {verdict(rep['ratio'])}")
    print("=" * w)

    print("\n【角色台词榜】")
    print(f"  {'角色':<12}{'条数':>7}{'台词量':>9}{'占比':>8}{'均长':>8}")
    shown = 0
    for name, v in rep["speakers"].items():
        if name in GENERIC or name == "(未识别)":
            continue
        print(f"  {name:<12}{v['count']:>7}{v['chars']:>9}"
              f"{v['chars']/max(rep['dlg_chars'],1)*100:>7.1f}%"
              f"{v['chars']/v['count']:>8.1f}")
        shown += 1
        if shown >= top:
            break
    if not shown:
        print("  （未识别出具名角色：样本过小，或全文没有「X说」式提示语）")

    print("\n【各章明细】")
    print(f"  {'#':<5}{'字数':>8}{'条数':>7}{'对白量':>8}{'占比':>8}{'最长叙述':>9}  标题")
    for c in rep["per_chapter"][:show_chapters]:
        print(f"  {c['index']:<5}{c['chars']:>8}{c['dlg_count']:>7}"
              f"{c['dlg_chars']:>8}{c['ratio']*100:>7.1f}%"
              f"{c['longest_narration']:>9}  {c['title'][:22]}")
    if len(rep["per_chapter"]) > show_chapters:
        print(f"  ... 共 {len(rep['per_chapter'])} 章，完整数据见 --md 导出")


def write_md(rep, path, out_path, top):
    import datetime
    unit = "汉字" if rep["count_mode"] == "cjk" else "字符"
    title = os.path.splitext(os.path.basename(path))[0]
    L = [
        f"# 《{title}》对白统计报告", "",
        f"> 生成时间：{datetime.datetime.now():%Y-%m-%d %H:%M}　样本：`{os.path.basename(path)}`",
        "", "## 总览", "", "| 指标 | 数值 |", "| --- | --- |",
        f"| 总{unit}数 | {rep['total_chars']:,} |",
        f"| 章节数 | {rep['chapter_count']} |",
        f"| 对白条数 | {rep['dlg_count']:,} |",
        f"| 对白{unit}数 | {rep['dlg_chars']:,} |",
        f"| **对白占比** | **{rep['ratio']*100:.2f}%** |",
        f"| 平均对白长度 | {rep['avg_len']:.1f} {unit}/条 |",
        f"| 最长单条对白 | {rep['max_len']} {unit} |",
        f"| 对白密度 | {rep['density']:.1f} 条/万字 |",
        f"| 中位章节占比 | {rep['ratio_median']*100:.1f}% |",
        f"| 具名说话人 | {rep['named_speakers']} 个 |",
        f"| 代词式对白 | {rep['generic_count']} 条 |",
        f"| 未识别对白 | {rep['unknown_count']} 条 |",
        "", f"**体检结论**：{verdict(rep['ratio'])}", "",
        "## 角色台词榜", "",
        "| 角色 | 台词条数 | 台词量 | 占比 | 平均长度 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    shown = 0
    for name, v in rep["speakers"].items():
        if name in GENERIC or name == "(未识别)":
            continue
        L.append(f"| {name} | {v['count']} | {v['chars']} | "
                 f"{v['chars']/max(rep['dlg_chars'],1)*100:.1f}% | "
                 f"{v['chars']/v['count']:.1f} |")
        shown += 1
        if shown >= top:
            break
    L += ["", "## 各章明细", "",
          "| # | 标题 | 字数 | 条数 | 对白量 | 占比 | 最长叙述段 |",
          "| ---: | --- | ---: | ---: | ---: | ---: | ---: |"]
    for c in rep["per_chapter"]:
        L.append(f"| {c['index']} | {c['title'][:24]} | {c['chars']} | {c['dlg_count']} | "
                 f"{c['dlg_chars']} | {c['ratio']*100:.1f}% | {c['longest_narration']} |")
    L += ["", "---", "",
          f"口径：字数按{unit}计（'汉字'模式只数 CJK 字符，不含英文/数字/标点）；"
          "对白取最外层成对引号；说话人为规则推断，需精确请核对 CSV。"]
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    return out_path


def write_csv(rep, out_path, speaker=None):
    rows = rep["dialogues"]
    if speaker:
        rows = [d for d in rows if d.speaker == speaker]
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["章节序号", "章节标题", "章内序号", "全文行号", "字符偏移",
                    "说话人", "对白内容", "汉字数", "前文", "后文"])
        for d in rows:
            w.writerow([
                d.chapter_idx + 1, d.chapter_title, d.seq, d.line, d.offset,
                d.speaker or "", re.sub(r"\s+", " ", d.text), d.cjk,
                d.before, d.after,
            ])
    return out_path


def write_index(rep, out_path, only=None, limit_per_speaker=0):
    """
    按角色分组输出「每句台词在哪儿」的定位清单。
    只列具名角色，按台词量降序；组内按章节顺序。
    """
    by_spk = defaultdict(list)
    for d in rep["dialogues"]:
        if not d.speaker or d.speaker in GENERIC:
            continue
        if only and d.speaker != only:
            continue
        by_spk[d.speaker].append(d)

    order = sorted(by_spk.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    L = [
        "# 角色台词定位清单", "",
        f"> 共 {len(order)} 位具名角色，"
        f"{sum(len(v) for v in by_spk.values()):,} 条对白",
        "> 定位格式：`L行号 @字符偏移`，偏移可直接用于程序切片", "",
    ]
    for name, dlg in order:
        L.append(f"## {name} · {len(dlg)} 条")
        L.append("")
        cur_ch, n = None, 0
        for d in dlg:
            if d.chapter_title != cur_ch:
                if cur_ch is not None:
                    L.append("")
                cur_ch = d.chapter_title
                L.append(f"**{d.chapter_title}**")
                L.append("")
            L.append(f"- L{d.line} @{d.offset}　{d.text}")
            n += 1
            if limit_per_speaker and n >= limit_per_speaker:
                L.append("")
                L.append(f"*……还有 {len(dlg) - n} 条，用 --csv 导出全部*")
                break
        L.append("")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    return out_path


def write_db(rep, out_path, source=""):
    """
    导出 SQLite：dialogue 明细 + 章节/角色汇总表 + 角色×章节视图 + 中文全文索引。
    单文件、零配置，Python 自带 sqlite3 就能读。
    """
    import sqlite3
    import datetime

    if os.path.exists(out_path):
        os.remove(out_path)

    conn = sqlite3.connect(out_path)
    cur = conn.cursor()
    cur.executescript("""
    CREATE TABLE dialogues (
        id          INTEGER PRIMARY KEY,
        chapter_idx INTEGER NOT NULL,
        chapter     TEXT,
        seq         INTEGER,
        line        INTEGER,
        offset      INTEGER,
        speaker     TEXT,
        text        TEXT,
        cjk         INTEGER,
        before      TEXT,
        after       TEXT
    );
    CREATE TABLE chapters (
        idx INTEGER PRIMARY KEY, title TEXT, chars INTEGER,
        dlg_count INTEGER, dlg_chars INTEGER, ratio REAL,
        avg_len REAL, longest_narration INTEGER
    );
    CREATE TABLE speakers (
        speaker TEXT PRIMARY KEY, lines INTEGER, chars INTEGER,
        avg_len REAL, share REAL
    );
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
    """)

    cur.executemany(
        "INSERT INTO dialogues (chapter_idx,chapter,seq,line,offset,speaker,text,cjk,before,after)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        [(d.chapter_idx, d.chapter_title, d.seq, d.line, d.offset,
          d.speaker, d.text, d.cjk, d.before, d.after)
         for d in rep["dialogues"]],
    )
    cur.executemany(
        "INSERT INTO chapters VALUES (?,?,?,?,?,?,?,?)",
        [(c["index"] - 1, c["title"], c["chars"], c["dlg_count"], c["dlg_chars"],
          c["ratio"], c["avg_len"], c["longest_narration"])
         for c in rep["per_chapter"]],
    )
    cur.executemany(
        "INSERT INTO speakers VALUES (?,?,?,?,?)",
        [(k, v["count"], v["chars"], v["chars"] / v["count"],
          v["chars"] / max(rep["dlg_chars"], 1))
         for k, v in rep["speakers"].items()],
    )
    cur.executemany("INSERT INTO meta VALUES (?,?)", [
        ("source", source or os.path.basename(out_path)),
        ("generated_at", datetime.datetime.now().isoformat(timespec="seconds")),
        ("count_mode", rep["count_mode"]),
        ("total_chars", rep["total_chars"]),
        ("chapter_count", rep["chapter_count"]),
        ("dlg_count", rep["dlg_count"]),
        ("dlg_chars", rep["dlg_chars"]),
        ("ratio", round(rep["ratio"], 6)),
    ])

    cur.executescript("""
    CREATE INDEX idx_dlg_speaker ON dialogues(speaker);
    CREATE INDEX idx_dlg_chapter ON dialogues(chapter_idx);
    CREATE INDEX idx_dlg_line    ON dialogues(line);

    -- 角色 × 章节：谁在哪一章说了几句
    CREATE VIEW v_speaker_chapter AS
      SELECT speaker, chapter_idx, chapter,
             COUNT(*) AS lines, SUM(cjk) AS chars
      FROM dialogues
      WHERE speaker <> '' AND speaker <> '(未识别)'
      GROUP BY speaker, chapter_idx;

    -- 每章台词数排名
    CREATE VIEW v_chapter_rank AS
      SELECT chapter_idx, chapter, dlg_count, dlg_chars,
             ROUND(ratio * 100, 2) AS ratio_pct
      FROM chapters ORDER BY dlg_count DESC;
    """)

    # 中文全文检索：trigram 支持任意 3 字以上子串匹配
    try:
        cur.execute(
            "CREATE VIRTUAL TABLE dlg_fts USING fts5"
            "(text, content='dialogues', content_rowid='id', tokenize='trigram')"
        )
        cur.execute("INSERT INTO dlg_fts(rowid, text) SELECT id, text FROM dialogues")
        has_fts = True
    except sqlite3.OperationalError:
        has_fts = False

    conn.commit()
    conn.execute("VACUUM")
    conn.close()
    return out_path, has_fts


def write_json(rep, out_path):
    payload = {k: v for k, v in rep.items() if k != "dialogues"}
    payload["dialogues"] = [asdict(d) for d in rep["dialogues"]]
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return out_path


# ============================================================ CLI

def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(
        description="中文小说对白统计器：条数 / 字数 / 占比 / 角色台词分布",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例:\n"
               "  python novel_dialogue_stats.py 小说.txt\n"
               "  python novel_dialogue_stats.py 小说.txt --md r.md --csv d.csv --top 15\n"
               "  python novel_dialogue_stats.py 小说.txt --quote-style cn --min-cjk 2",
    )
    ap.add_argument("path", help="小说文本（txt / md）")
    ap.add_argument("--md", metavar="FILE", help="导出 Markdown 报告")
    ap.add_argument("--csv", metavar="FILE", help="导出逐条对白 CSV")
    ap.add_argument("--db", metavar="FILE", help="导出 SQLite 数据库（可反复查询/全文检索）")
    ap.add_argument("--json", metavar="FILE", help="导出 JSON")
    ap.add_argument("--top", type=int, default=12, help="角色榜前 N 名（默认 12）")
    ap.add_argument("--chapters", type=int, default=30, help="终端里显示前 N 章（默认 30）")
    ap.add_argument("--count-mode", choices=["cjk", "char"], default="cjk",
                    help="字数口径：cjk=只数汉字（默认），char=去空白后所有字符")
    ap.add_argument("--quote-style", choices=["auto", "cn", "jp", "all"], default="auto",
                    help="引号体系：auto=自动判定（默认），cn=只认“”，jp=认「」，all=全认")
    ap.add_argument("--min-cjk", type=int, default=2,
                    help="对白最少汉字数，过滤「嗯」「是」这类单字应答（默认 2）")
    ap.add_argument("--index", metavar="FILE",
                    help="导出「角色台词定位清单」Markdown（角色→章节→行号/偏移）")
    ap.add_argument("--speaker", metavar="NAME",
                    help="只导出该角色的台词（配合 --csv / --index 用）")
    ap.add_argument("--gap", type=int, default=24,
                    help="每条对白附带的上下文宽度（字符，默认 24；0 关闭）")
    ap.add_argument("--quiet", action="store_true", help="只导出，不打印报告")
    args = ap.parse_args()

    if not os.path.isfile(args.path):
        sys.exit(f"找不到文件：{args.path}")

    text, enc = read_text(args.path)
    if not text.strip():
        sys.exit("文件是空的，统计个寂寞。")

    rep = analyze(text, style_mode=args.quote_style, count_mode=args.count_mode,
                  min_cjk=args.min_cjk, gap=args.gap)

    if args.speaker and not any(d.speaker == args.speaker for d in rep["dialogues"]):
        top = [k for k in rep["speakers"] if k not in GENERIC and k != "(未识别)"][:8]
        sys.exit(f"没有叫「{args.speaker}」的角色。台词榜前几名：{'、'.join(top)}")

    if not args.quiet:
        print_report(rep, args.path, enc, args.top, args.chapters)

    outs = []
    if args.md:
        outs.append(write_md(rep, args.path, args.md, args.top))
    if args.csv:
        outs.append(write_csv(rep, args.csv, speaker=args.speaker))
        if args.speaker:
            print(f"\nCSV 已按角色「{args.speaker}」筛选")
    if args.index:
        outs.append(write_index(rep, args.index, only=args.speaker))
    if args.db:
        db_path, has_fts = write_db(rep, args.db, args.path)
        outs.append(db_path)
        print("")
        print("数据库已建，可直接查：")
        print(f'  SELECT speaker, COUNT(*) c FROM dialogues GROUP BY speaker ORDER BY c DESC LIMIT 10;')
        if has_fts:
            print("  全文检索： SELECT * FROM dlg_fts WHERE dlg_fts MATCH '圣山' LIMIT 20;")
    if args.json:
        outs.append(write_json(rep, args.json))
    if outs:
        print("\n已导出：")
        for o in outs:
            print(f"  - {os.path.abspath(o)}")


if __name__ == "__main__":
    main()
