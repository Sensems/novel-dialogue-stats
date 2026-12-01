# SQLite 常用查询

`--db` 导出的库结构：

| 对象 | 说明 |
| --- | --- |
| `dialogues` | 主表，每条对白一行（含章节、行号、字符偏移、说话人、内容、前后文） |
| `chapters` | 章节汇总（字数、对白条数、占比、最长叙述段） |
| `speakers` | 角色汇总（台词条数、字数、平均长度、占比） |
| `meta` | 元信息（源文件、生成时间、总字数、总占比） |
| `v_speaker_chapter` | 视图：角色 × 章节，谁在哪章说了几句 |
| `v_chapter_rank` | 视图：章节按台词数排名 |
| `dlg_fts` | FTS5 全文索引（trigram） |

用 Python 直连：

```python
import sqlite3
conn = sqlite3.connect("小说.db")
conn.row_factory = sqlite3.Row
```

## 全文检索怎么选

**trigram 索引只匹配 3 个字符以上的查询**，这是 FTS5 trigram 的硬限制，不是 bug。

| 关键词长度 | 用什么 | 实测耗时（39k 条） |
| --- | --- | --- |
| ≥ 3 字（`女巫共助会`） | `dlg_fts MATCH` | 0.2 ms |
| 1~2 字（`魔鬼`、`圣山`） | `LIKE '%魔鬼%'` | 13 ms |

两字用 LIKE 慢不到哪去，39k 行的全表扫描一顿饭的功夫都不到，别为这个折腾分词器。

```sql
-- 3 字以上：走索引
SELECT d.speaker, d.chapter, d.text
FROM dlg_fts f JOIN dialogues d ON d.id = f.rowid
WHERE dlg_fts MATCH '女巫共助会';

-- 2 字：直接 LIKE
SELECT speaker, chapter, text FROM dialogues WHERE text LIKE '%魔鬼%' LIMIT 20;
```

> JOIN 时两张表都有 `text` 列，记得写 `d.text`，否则报 `ambiguous column name`。

## 常用查询

```sql
-- 台词榜
SELECT speaker, lines, chars, ROUND(share*100,1) AS pct
FROM speakers WHERE speaker NOT LIKE '(%' ORDER BY lines DESC LIMIT 20;

-- 某角色的全部台词（按章节顺序）
SELECT chapter, chapter_idx, seq, line, text
FROM dialogues WHERE speaker = '罗兰' ORDER BY chapter_idx, seq;

-- 某角色在某章说了什么
SELECT seq, line, text FROM dialogues
WHERE speaker = '罗兰' AND chapter_idx = 327 ORDER BY seq;

-- 某章所有人的对白（按原文顺序）
SELECT speaker, line, text FROM dialogues
WHERE chapter_idx = 327 ORDER BY seq;

-- 某角色出场跨度：跨了多少章
SELECT speaker, COUNT(DISTINCT chapter_idx) AS chapters, COUNT(*) AS lines
FROM dialogues WHERE speaker NOT LIKE '(%'
GROUP BY speaker ORDER BY chapters DESC LIMIT 20;

-- 每章对白占比排名（找对话最密的章节）
SELECT chapter_idx, chapter, dlg_count, ROUND(ratio*100,2) AS pct
FROM chapters ORDER BY ratio DESC LIMIT 20;

-- 找水字数章节：叙述段超长的
SELECT chapter_idx, chapter, chars, longest_narration
FROM chapters ORDER BY longest_narration DESC LIMIT 20;

-- 某章的角色台词分布（用视图）
SELECT speaker, lines, chars FROM v_speaker_chapter
WHERE chapter_idx = 7 ORDER BY lines DESC;

-- 台词最长的单句（谁在念稿）
SELECT speaker, chapter, cjk, text FROM dialogues
ORDER BY cjk DESC LIMIT 10;

-- 两人对手戏：同一章内相邻的来回
SELECT a.speaker AS A, b.speaker AS B, COUNT(*) AS turns
FROM dialogues a JOIN dialogues b
  ON a.chapter_idx = b.chapter_idx AND b.seq = a.seq + 1
WHERE a.speaker <> '' AND b.speaker <> '' AND a.speaker <> b.speaker
GROUP BY A, B ORDER BY turns DESC LIMIT 15;
```

## 导出子集

```python
import pandas as pd
df = pd.read_sql("SELECT * FROM dialogues WHERE speaker='罗兰'", conn)
df.to_csv("罗兰台词.csv", index=False)
```

或者纯标准库：

```python
import csv, sqlite3
rows = conn.execute("SELECT * FROM dialogues WHERE speaker='罗兰'")
with open("罗兰台词.csv", "w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f)
    w.writerow([d[0] for d in rows.description])
    w.writerows(rows)
```

## 回原文

`offset` 指向开引号本身：

```python
text = open("小说.txt", encoding="utf-8-sig").read()
for off, s in conn.execute("SELECT offset, text FROM dialogues WHERE speaker='罗兰' LIMIT 3"):
    print(text[off:off+len(s)+2])
```

注意编码：`utf-8-sig` 读法会吃掉 BOM，偏移与库内一致；用 `gbk` 读再切片会错位。
