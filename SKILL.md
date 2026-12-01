---
name: novel-dialogue-stats
description: "统计中文小说的对白数据并精确定位每一句话。输出对白条数、字数、占比、角色台词排行、各章对白密度与叙述节奏；可导出逐条对白 CSV、SQLite 数据库（含中文全文索引）、角色台词定位清单（精确到章节/行号/字符偏移）。当用户提到统计小说对白、对话占比、台词量、角色说话次数、谁话最多、对白提取、某句台词在哪一章、小说文本分析、剧本改编前处理时使用。"
license: MIT
compatibility: 需要 Python 3.8+；无第三方依赖，不需要 pip install
metadata:
  version: "1.2"
  language: zh-CN
  repository: https://github.com/Sensems/novel-dialogue-stats
---

# 中文小说对白统计

对一本中文小说（TXT / MD）做对白层面的量化体检：说了多少句、占多少、谁话最多、哪几章几乎没对话，以及**每句话在原文的哪个位置**。

## 什么时候用

用户提到下面这类需求时触发：

- 统计对白数量 / 对话占比 / 台词量
- 谁话最多、某个角色说了多少
- 这本书对话是不是太少、哪几章在灌水
- 把对白抽出来做剧本、角色语料、配音脚本
- 某句台词/某个角色的台词出现在哪一章、哪一行

**不适用**：英文小说、剧本格式（角色名独立成行）、PDF/EPUB 直读。遇到这几种先说明限制。

## 怎么跑

脚本：`scripts/novel_dialogue_stats.py`

```bash
# 最简
python scripts/novel_dialogue_stats.py 小说.txt

# 常用：报告 + 定位清单
python scripts/novel_dialogue_stats.py 小说.txt --md 报告.md --index 定位.md

# 用户关心某个角色
python scripts/novel_dialogue_stats.py 小说.txt --speaker 罗兰 --csv 罗兰.csv --index 罗兰定位.md

# 要做反复查询
python scripts/novel_dialogue_stats.py 小说.txt --db 小说.db
```

Windows 下 `python` 不可用时换 `py`。脚本零依赖，不用 pip install。

### 参数速查

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `path` | 必填 | 小说文本 TXT / MD |
| `--md FILE` | 无 | Markdown 报告（含全量章节表） |
| `--csv FILE` | 无 | 逐条对白，十列带行号与字符偏移 |
| `--index FILE` | 无 | 角色台词定位清单（角色 → 章节 → 行号） |
| `--db FILE` | 无 | SQLite（明细 + 汇总 + 视图 + 全文索引） |
| `--json FILE` | 无 | JSON |
| `--speaker NAME` | 无 | 只导出该角色的台词 |
| `--gap N` | 24 | 每条对白附带的上下文字符数，0 关闭 |
| `--top N` | 12 | 角色榜显示前 N 名 |
| `--chapters N` | 30 | 终端显示前 N 章 |
| `--count-mode` | `cjk` | `cjk` 只数汉字；`char` 数去空白后所有字符 |
| `--quote-style` | `auto` | `auto` 判定；`cn` 只认 `“”`；`jp` 认 `「」`；`all` 全认 |
| `--min-cjk` | 2 | 对白最少汉字数，过滤「嗯」「是」 |
| `--quiet` | 关 | 只导出不打屏 |

## 结果怎么讲给用户

### 对白占比是主指标

| 占比 | 说法 |
| --- | --- |
| < 10% | 几乎没对白，纯叙述 / 散文体 |
| 10~20% | 叙述主导，对白很少 |
| 20~35% | 叙述为主，传统长篇常见 |
| 35~55% | 叙事与对白均衡，大众小说舒适区 |
| 55~72% | 对白驱动，轻小说 / 都市 / 言情常见 |
| > 72% | 接近剧本体，只剩舞台提示 |

表述时说明这是写作圈的经验区间，不是行业标准。

其他指标：

- **对白密度**（条/万字）：越高对话越碎、换人越频繁
- **平均对白长**：20~25 字是网文常态，超 40 字说明有人在念稿
- **中位章节占比**：比全局占比抗极值
- **最长叙述段**：超 1500 字基本可以怀疑水字数
- **说话人三档**：具名 / 代词 / 未识别。未识别 20%~30% 属正常，别当成 bug 解释

### 定位

用户问「这句在哪儿」时用 `--index`：

```markdown
## 罗兰 · 3169 条

**第二章 女巫安娜（上）**

- L73 @3831　早一天晚一天有什么关系，
```

`L` 是全文行号，`@` 是字符偏移，指向开引号本身，`text[offset:offset+len]` 可精确切片回原文。偏移验证过 200/200 命中。

### CSV 还是 SQLite

| 场景 | 给谁 |
| --- | --- |
| 打开看、Excel、发给别人 | CSV |
| 反复按角色/章节筛、全文搜 | SQLite |

SQLite 的 `--db` 含两个视图和 FTS5 索引。**中文检索有个坑**：trigram 只匹配 3 字以上，搜「魔鬼」会返回 0 条，要让用户改用 `LIKE`。常用 SQL 见 `references/queries.md`。

## 注意事项

- 说话人归属是规则推断，准确率 75%~85%，**不要向用户承诺 100% 准确**；要精确就导出 CSV 人工核对
- 角色名偶发截断（`伊莎贝拉` → `伊莎贝`），报告里发现明显错误可以说明
- 引号体系判错时用 `--quote-style cn/all` 兜底
- 跑完先看「残损引号」「广告行」「「」判定」三行，这三项异常说明文本质量问题

实现原理（引号判定、角色表清洗、性能优化）见 `references/implementation.md`，改动脚本前必读。统计口径见 `references/metrics.md`。
