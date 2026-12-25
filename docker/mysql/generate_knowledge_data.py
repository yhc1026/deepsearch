#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 docs/knowledge_base 生成 DeepSearch 专业知识库 SQL（三张表）。

用法：
    cd docker/mysql && python generate_knowledge_data.py

产物：同目录下的 knowledge.sql（DDL + INSERT 数据），由 docker-compose 挂载为
      docker-entrypoint-initdb.d/02-knowledge.sql 在 MySQL 首次初始化时导入。

三张表：
  1. model_releases      —— 近一年发布的大模型（发布日期/跑分/母公司/国家）
  2. nasdaq_index        —— 纳斯达克指数近 5 年点位（来自 Stooq 免费日线 CSV）
  3. figure_statements   —— 美国科技界名人公开言论（马斯克/黄仁勋/扎克伯格等）

数据说明：
  - model_releases / figure_statements 的数据直接解析自 docs/knowledge_base 的
    Markdown 文件（YAML frontmatter + 正文），fact 均来自各文件标注的来源。
  - 跑分记录（benchmarks）为启发式正则抽取，存为 JSON 数组，非完整跑分表；
    完整参数与跑分仍保留在 summary / content 中。
  - nasdaq_index 优先从 Stooq 拉取真实日线数据；离线时回退到知识库新闻里
    已出现的少量真实点位锚点，并提示用 loader 补全。
"""
from __future__ import annotations

import json
import pathlib
import re
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
KB = ROOT / "docs" / "knowledge_base"
OUT = pathlib.Path(__file__).resolve().parent / "knowledge.sql"

MODEL_DIR = KB / "01-模型发布"
FIGURE_DIR = KB / "04-企业家言论"

# ---------------------------------------------------------------------------
# 模型发布映射：文件名 -> (模型名, 母公司, 国家)
# 由 entities/标题人工校准，保证母公司与国家准确。
# ---------------------------------------------------------------------------
MODEL_MAP = {
    # 国际 001-050
    "001-gpt6-astra-launch": ("GPT-6 Astra", "OpenAI", "美国"),
    "002-gpt6-sol-luna": ("GPT-6 Sol / GPT-6 Luna", "OpenAI", "美国"),
    "003-gpt6-open-all-intelligent-ui": ("GPT-6（ChatGPT）", "OpenAI", "美国"),
    "004-gpt63-astra": ("GPT-6.3 Astra", "OpenAI", "美国"),
    "005-haiku-55-launch": ("Haiku 5.5", "Anthropic", "美国"),
    "006-reka-edge": ("Reka Edge", "Reka", "美国"),
    "007-mistral-small-4": ("Mistral Small 4", "Mistral AI", "法国"),
    "008-stable-audio-3": ("Stable Audio 3.0", "Stability AI", "英国"),
    "009-claude-fable-5-mythos-5": ("Claude Fable 5 / Mythos 5", "Anthropic", "美国"),
    "010-claude-sonnet-5": ("Claude Sonnet 5", "Anthropic", "美国"),
    "011-meta-muse-image-video": ("Muse Image / Muse Video", "Meta", "美国"),
    "012-meta-muse-spark-11": ("Muse Spark 1.1", "Meta", "美国"),
    "013-grok-45": ("Grok 4.5", "SpaceX Super Intelligence (xAI)", "美国"),
    "014-flux-3": ("FLUX 3", "Black Forest Labs", "德国"),
    "015-claude-opus-5": ("Claude Opus 5", "Anthropic", "美国"),
    "016-grok-voice-20": ("Grok Voice 2.0", "SpaceX Super Intelligence (xAI)", "美国"),
    "017-grok-46": ("Grok 4.6", "SpaceX Super Intelligence (xAI)", "美国"),
    "018-runway-solaris": ("Solaris", "Runway", "美国"),
    "019-runway-gwm-worlds-2": ("GWM Worlds 2", "Runway", "美国"),
    "020-cognition-swe-2": ("SWE-2", "Cognition", "美国"),
    "021-claude-fable-51": ("Claude Fable 5.1", "Anthropic", "美国"),
    "022-grok-47": ("Grok 4.7", "SpaceX Super Intelligence (xAI)", "美国"),
    "023-claude-opus-55": ("Claude Opus 5.5", "Anthropic", "美国"),
    "024-claude-sonnet-55": ("Claude Sonnet 5.5", "Anthropic", "美国"),
    "025-reka-rho-1": ("Rho-1", "Reka", "美国"),
    "026-mistral-large-4": ("Mistral Large 4", "Mistral AI", "法国"),
    "027-mistral-large-4-oss": ("Mistral Large 4 OSS", "Mistral AI", "法国"),
    "028-gemini-omni-12-flash": ("Gemini Omni 1.2 Flash", "Google DeepMind", "美国"),
    "029-claude-fable-52": ("Claude Fable 5.2", "Anthropic", "美国"),
    "030-gemini-4-carbon": ("Gemini 4 Carbon", "Google DeepMind", "美国"),
    "031-alphaproof-code": ("AlphaProof Code", "Google DeepMind", "美国"),
    "032-alphagenome-2": ("AlphaGenome 2", "Google DeepMind", "美国"),
    "033-gemini-4-hydrogen": ("Gemini 4 Hydrogen", "Google DeepMind", "美国"),
    "034-gemini-4-neon": ("Gemini 4 Neon", "Google DeepMind", "美国"),
    "035-genie-4": ("Genie 4", "Google DeepMind", "美国"),
    "036-cellgemma": ("CellGemma", "Google DeepMind", "美国"),
    "037-gemini-4-live": ("Gemini 4 Live", "Google DeepMind", "美国"),
    "038-flux-31-image": ("FLUX 3.1 Image", "Black Forest Labs", "德国"),
    "039-nano-banana-3": ("Nano Banana 3", "Google DeepMind", "美国"),
    "040-flux-31-video": ("FLUX 3.1 Video", "Black Forest Labs", "德国"),
    "041-gemini-transcribe-1": ("Gemini Transcribe 1", "Google DeepMind", "美国"),
    "042-gemini-decision-2": ("Gemini Decision 2", "Google DeepMind", "美国"),
    "043-lyria-4": ("Lyria 4", "Google DeepMind", "美国"),
    "044-gemini-live-1-duplex-1": ("Gemini Live 1 / Duplex 1", "Google DeepMind", "美国"),
    "045-gemini-titanium": ("Gemini Titanium", "Google DeepMind", "美国"),
    "046-mistral-5-nano-flash": ("Mistral 5 Nano / Flash", "Mistral AI", "法国"),
    "047-gemini-helium": ("Gemini Helium", "Google DeepMind", "美国"),
    "048-claude-opus-56-sonnet-56": ("Claude Opus 5.6 / Sonnet 5.6", "Anthropic", "美国"),
    "049-gpt-62-cyber": ("GPT-6.2 Cyber", "OpenAI", "美国"),
    "050-gpt-ada": ("GPT-Ada", "OpenAI", "美国"),
    # 中国 051-100
    "051-deepseek-v4-preview": ("DeepSeek-V4（预览版）", "DeepSeek", "中国"),
    "052-deepseek-v41-flash": ("DeepSeek-V4.1-Flash", "DeepSeek", "中国"),
    "053-deepseek-v41-flash-1214": ("DeepSeek-V4.1-Flash（1214）", "DeepSeek", "中国"),
    "054-deepseek-v4-pro-ga": ("DeepSeek-V4-Pro", "DeepSeek", "中国"),
    "055-qwen35-open-source": ("Qwen3.5", "阿里通义千问", "中国"),
    "056-qwen36-open-source": ("Qwen3.6", "阿里通义千问", "中国"),
    "057-qwen38-24t-a95b": ("Qwen3.8", "阿里通义千问", "中国"),
    "058-qwen4-35b-a3b": ("Qwen4", "阿里通义千问", "中国"),
    "059-qwen-image-21": ("Qwen-Image-2.1", "阿里通义千问", "中国"),
    "060-qwen4-max": ("Qwen4-Max", "阿里云", "中国"),
    "061-kimi-k25": ("Kimi K2.5", "月之暗面", "中国"),
    "062-kimi-k26": ("Kimi K2.6", "月之暗面", "中国"),
    "063-kimi-agent-swarm": ("Kimi Agent Swarm", "月之暗面", "中国"),
    "064-kimi-k3": ("Kimi K3", "月之暗面", "中国"),
    "065-kimi-k31-pro": ("Kimi K3.1 Pro", "月之暗面", "中国"),
    "066-kimi-k32-flash": ("Kimi K3.2 Flash", "月之暗面", "中国"),
    "067-glm-image": ("GLM-Image", "智谱", "中国"),
    "068-glm-5": ("GLM-5", "智谱", "中国"),
    "069-glm-51": ("GLM-5.1", "智谱", "中国"),
    "070-glm-52": ("GLM-5.2", "智谱", "中国"),
    "071-glm-53": ("GLM-5.3", "智谱", "中国"),
    "072-glm-53-flash": ("GLM-5.3-Flash", "智谱", "中国"),
    "073-minimax-speech-28": ("MiniMax Speech 2.8", "MiniMax", "中国"),
    "074-minimax-m25": ("MiniMax M2.5", "MiniMax", "中国"),
    "075-minimax-m27": ("MiniMax M2.7", "MiniMax", "中国"),
    "076-minimax-m3": ("MiniMax M3", "MiniMax", "中国"),
    "077-minimax-h3": ("MiniMax H3", "MiniMax", "中国"),
    "078-minimax-music-30": ("MiniMax Music 3.0", "MiniMax", "中国"),
    "079-minimax-m31-flash": ("MiniMax M3.1 Flash", "MiniMax", "中国"),
    "080-minimax-h3-image": ("MiniMax H3-Image", "MiniMax", "中国"),
    "081-minimax-m4": ("MiniMax M4", "MiniMax", "中国"),
    "082-seedance-20": ("Seedance 2.0", "字节跳动", "中国"),
    "083-seed-20": ("Seed2.0", "字节跳动", "中国"),
    "084-seedrealtime": ("SeedRealtime", "字节跳动", "中国"),
    "085-seedream-55": ("Seedream 5.5", "字节跳动", "中国"),
    "086-seed-audio-15": ("Seed Audio 1.5", "字节跳动", "中国"),
    "087-seed3d-30": ("Seed3D 3.0", "字节跳动", "中国"),
    "088-ernie-51": ("ERNIE 5.1", "百度", "中国"),
    "089-ernie-55-flash-preview": ("ERNIE 5.5 Flash Preview", "百度", "中国"),
    "090-step-37-flash": ("Step-3.7-Flash", "阶跃星辰", "中国"),
    "091-step-5-preview": ("Step-5 Preview", "阶跃星辰", "中国"),
    "092-step-5": ("Step 5", "阶跃星辰", "中国"),
    "093-hunyuan-hy4-preview": ("Hy4-preview", "腾讯混元", "中国"),
    "094-hunyuan-hy4-flash": ("Hy4-flash", "腾讯混元", "中国"),
    "095-pixverse-v7": ("PixVerse V7", "爱诗科技", "中国"),
    "096-kling-45-preview": ("Kling 4.5 Preview", "快手", "中国"),
    "097-vidu-q4": ("Vidu Q4 Preview", "生数科技", "中国"),
    "098-mureka-v96": ("Mureka V9.6", "昆仑万维", "中国"),
    "099-zdtaichu-51-4b": ("ZDTaichu5.1-4B", "紫东太初", "中国"),
    "100-agibot-go3-preview": ("AgiBot GO-3 Preview", "智元机器人", "中国"),
}

# ---------------------------------------------------------------------------
# 人物映射：文件名 slug 前缀 -> 中文名（None 表示排除，非“美国科技界”人物）
# ---------------------------------------------------------------------------
PERSON_SLUG = {
    "jensen": "黄仁勋", "huang": "黄仁勋", "nvidia": "黄仁勋",
    "musk": "马斯克",
    "altman": "奥特曼",
    "amodei": "阿莫代伊",
    "pichai": "皮查伊",
    "nadella": "纳德拉",
    "zuckerberg": "扎克伯格",
    "hassabis": "哈萨比斯",
    "hinton": "辛顿",
    "lecun": "杨立昆",
    "karpathy": "卡帕西",
    "keller": "凯勒",
    # 以下为中国/华人企业家，不属于“美国科技界名人”表，排除
    "zhu-xiaohu": None, "liang-wenfeng": None, "wang-xingxing": None,
    "yang-zhilin": None, "li-yanhong": None, "ren-zhengfei": None,
    "lei-jun": None, "wang-xiaochuan": None, "kai-fu-lee": None,
    "shen-xiangyang": None, "zhou-hongyi": None,
}

# 中文名 -> (英文名, 所属公司, 国籍)
PERSON_META = {
    "黄仁勋": ("Jensen Huang", "英伟达 NVIDIA", "美国"),
    "马斯克": ("Elon Musk", "特斯拉 / xAI / SpaceX", "美国"),
    "奥特曼": ("Sam Altman", "OpenAI", "美国"),
    "阿莫代伊": ("Dario Amodei", "Anthropic", "美国"),
    "皮查伊": ("Sundar Pichai", "Google / Alphabet", "美国"),
    "纳德拉": ("Satya Nadella", "Microsoft", "美国"),
    "扎克伯格": ("Mark Zuckerberg", "Meta", "美国"),
    "哈萨比斯": ("Demis Hassabis", "Google DeepMind", "英国"),
    "辛顿": ("Geoffrey Hinton", "多伦多大学 / 前 Google", "英国/加拿大"),
    "杨立昆": ("Yann LeCun", "Meta", "法国"),
    "卡帕西": ("Andrej Karpathy", "Eureka Labs", "美国"),
    "凯勒": ("Jim Keller", "Tenstorrent", "美国"),
}


def parse_frontmatter(text: str) -> tuple[dict, str]:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
    if not m:
        return {}, text
    fm: dict = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip()
    return fm, text[m.end():]


def norm_date(d: str) -> str:
    """把 YYYY / YYYY-MM / YYYY-MM-DD 归一成 DATE 字符串。"""
    d = d.strip()
    if re.fullmatch(r"\d{4}", d):
        return d + "-01-01"
    if re.fullmatch(r"\d{4}-\d{2}", d):
        return d + "-01"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        return d
    return ""


def intro_and_content(body: str) -> tuple[str, str]:
    """返回 (引言段落, 详情段落)。"""
    lines = body.splitlines()
    # 去掉 H1 标题行（以 # 开头）与空行
    paragraphs: list[str] = []
    cur: list[str] = []
    for line in lines:
        s = line.strip()
        if s.startswith("#"):
            continue
        if s.startswith("## "):
            if cur:
                paragraphs.append(" ".join(cur))
                cur = []
            continue
        if s:
            cur.append(s)
        else:
            if cur:
                paragraphs.append(" ".join(cur))
                cur = []
    if cur:
        paragraphs.append(" ".join(cur))

    intro = paragraphs[0] if paragraphs else ""
    # 详情 = 第二段（跳过“## 详情”标题后的第一段），若有
    content = paragraphs[1] if len(paragraphs) > 1 else ""
    return intro, content


BENCH_NAME = (
    r"Multi-SWE-Bench|SWE[- ]?Bench(?:\s+(?:Pro|Verified))?|SWE\s+Marathon|"
    r"DeepSWE|Terminal[- ]Bench|ARC-AGI|Frontier[- ]?Bench|CursorBench|"
    r"Arena\s+Search|MMLU\S*|GPQA\S*|HumanEval\S*|AIME\s*\d*|"
    r"LiveCodeBench\S*|LMArena\S*|BrowseComp|MCP\s+Atlas|KernelBench\s*\w*"
)
# 百分比得分：紧跟基准名（≤8 个非 % 字符，可夹版本号如 "2.1"/"1.0"）出现「x%」。
BENCH_PCT_RE = re.compile(
    rf"({BENCH_NAME})[^%]{{0,8}}?(\d+(?:\.\d+)?\s*%)"
)
# 无百分号的原始分（如 "Arena Search 得分 1223"）：要求紧跟分数动词。
BENCH_RAW_RE = re.compile(
    rf"({BENCH_NAME})[^0-9]{{0,8}}?(?:得分|得|达|为|达到|刷新至|录得|取得|斩获|报)\s*(\d+(?:\.\d+)?)"
)


def extract_benchmarks(text: str) -> list[dict]:
    result: list[dict] = []
    index: dict[tuple[str, str], int] = {}

    def consider(name: str, score: str) -> None:
        key = (name, score.rstrip("%").strip())
        if key in index:
            i = index[key]
            if score.endswith("%") and not result[i]["score"].endswith("%"):
                result[i]["score"] = score  # 优先保留带 % 的写法
            return
        index[key] = len(result)
        result.append({"benchmark": name, "score": score})

    for m in BENCH_PCT_RE.finditer(text):
        consider(re.sub(r"\s+", " ", m.group(1)).strip(), m.group(2).strip())
    for m in BENCH_RAW_RE.finditer(text):
        consider(re.sub(r"\s+", " ", m.group(1)).strip(), m.group(2).strip())
    return result[:8]


def esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "''")


def sql_lit(s: str) -> str:
    return "'" + esc(s) + "'"


def json_lit(obj) -> str:
    return "'" + esc(json.dumps(obj, ensure_ascii=False)) + "'"


def build_models() -> list[str]:
    rows: list[str] = []
    files = sorted(MODEL_DIR.glob("*.md"))
    for f in files:
        if f.stem not in MODEL_MAP:
            print(f"[warn] 未在 MODEL_MAP 中找到: {f.stem}", file=sys.stderr)
            continue
        model_name, company, country = MODEL_MAP[f.stem]
        fm, body = parse_frontmatter(f.read_text(encoding="utf-8"))
        date = norm_date(fm.get("date", ""))
        category = fm.get("category", "")
        intro, content = intro_and_content(body)
        summary = intro
        benches = extract_benchmarks(body)
        source = fm.get("source", "")
        url = fm.get("url", "")
        rows.append(
            "("
            + ", ".join([
                sql_lit(model_name), sql_lit(company), sql_lit(country),
                sql_lit(date) if date else "NULL",
                sql_lit(category) if category else "NULL",
                json_lit(benches),
                sql_lit(summary) if summary else "NULL",
                sql_lit(source) if source else "NULL",
                sql_lit(url) if url else "NULL",
            ])
            + ")"
        )
    return rows


def build_figures() -> list[str]:
    rows: list[str] = []
    files = sorted(FIGURE_DIR.glob("*.md"))
    for f in files:
        stem = re.sub(r"^\d+-", "", f.stem)
        parts = stem.split("-")
        key = None
        for i in range(len(parts), 0, -1):
            cand = "-".join(parts[:i])
            if cand in PERSON_SLUG:
                key = cand
                break
        if key is None:
            print(f"[warn] 未识别人物: {f.stem}", file=sys.stderr)
            continue
        person = PERSON_SLUG[key]
        if person is None:
            continue  # 排除中国/华人企业家
        en, company, nationality = PERSON_META[person]
        fm, body = parse_frontmatter(f.read_text(encoding="utf-8"))
        date = norm_date(fm.get("date", ""))
        intro, content = intro_and_content(body)
        summary = intro[:500]
        # 渠道启发式：正文含“长文/X/Twitter/博客”按社媒，否则“媒体/公开言论”
        channel = "媒体/公开言论"
        lower = body.lower()
        if "长文" in body or "letter" in lower or "博客" in body or "twitter" in lower or " x " in (" " + lower + " "):
            channel = "博客/社媒"
        source = fm.get("source", "")
        url = fm.get("url", "")
        rows.append(
            "("
            + ", ".join([
                sql_lit(person), sql_lit(en), sql_lit(company),
                sql_lit(nationality),
                sql_lit(date) if date else "NULL",
                sql_lit(channel),
                sql_lit(summary) if summary else "NULL",
                sql_lit(content) if content else "NULL",
                sql_lit(source) if source else "NULL",
                sql_lit(url) if url else "NULL",
            ])
            + ")"
        )
    return rows


# ---------------------------------------------------------------------------
# 纳斯达克：优先 Stooq 日线（近 5 年），失败则回退到知识库新闻锚点
# ---------------------------------------------------------------------------
def fetch_nasdaq() -> list[tuple[str, str, str, str, str, str]]:
    """返回 [(date, close, open, high, low, volume), ...]，日期升序。"""
    # Stooq 免费 CSV：Date,Open,High,Low,Close,Volume（无鉴权）
    url = "https://stooq.com/q/d/l/?s=^NDQ&i=d"
    req = urllib.request.Request(url, headers={"User-Agent": "deepsearch-etl/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        print(f"[warn] Stooq 拉取失败（{e}），回退到新闻锚点", file=sys.stderr)
        return []
    lines = [ln for ln in data.splitlines() if ln.strip()]
    if not lines or "Date" not in lines[0]:
        return []
    out: list[tuple[str, str, str, str, str, str]] = []
    for ln in lines[1:]:
        p = ln.split(",")
        if len(p) < 5 or not p[0]:
            continue
        date, openp, high, low, close = p[0], p[1], p[2], p[3], p[4]
        vol = p[5] if len(p) > 5 else "0"
        if not close or close.lower() == "n/d":
            continue
        out.append((date, close, openp, high, low, vol))
    return out


NASDAQ_FALLBACK = [
    # 来自知识库新闻文件中的真实纳指点位（日期, 收盘）
    ("2026-10-06", "27599.79"),
    ("2026-11-20", "22617.73"),
]


def build_nasdaq() -> tuple[list[str], bool]:
    rows: list[str] = []
    data = fetch_nasdaq()
    if data:
        # 只保留近 5 年（2021-12-26 ~ 2026-12-26）
        for date, close, openp, high, low, vol in data:
            if date < "2021-12-26":
                continue
            rows.append(
                "("
                + ", ".join([
                    sql_lit(date), sql_lit(close),
                    sql_lit(openp) if openp else "NULL",
                    sql_lit(high) if high else "NULL",
                    sql_lit(low) if low else "NULL",
                    sql_lit(vol) if vol else "NULL",
                    sql_lit("Stooq ^NDQ"),
                ])
                + ")"
            )
        return rows, True
    for date, close in NASDAQ_FALLBACK:
        rows.append(
            "("
            + ", ".join([
                sql_lit(date), sql_lit(close),
                "NULL", "NULL", "NULL", "NULL",
                sql_lit("knowledge_base 新闻锚点"),
            ])
            + ")"
        )
    return rows, False


DDL = """-- ===========================================================================
-- DeepSearch 专业知识库：近一年科技发展结构化数据
-- 三张表（按创建顺序无外键依赖）：model_releases → nasdaq_index → figure_statements
-- 由 docker-compose 挂载为 docker-entrypoint-initdb.d/02-knowledge.sql
-- ===========================================================================

-- 显式声明连接字符集，避免中文以 latin1 读入导致乱码（同旧 mysql.sql 的处理）
SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci;

USE deepsearch_db;

-- 清理旧的「专业知识」演示表（制药：drugs/inventory/sales_records），
-- 本次重构将其替换为下方三张近一年科技发展相关的表。
DROP TABLE IF EXISTS drugs, inventory, sales_records;

-- ---------------------------------------------------------------------------
-- 1. 大模型发布表：近一年发布的大模型（发布日期 / 跑分记录 / 母公司 / 国家）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS model_releases (
    id             INT PRIMARY KEY AUTO_INCREMENT,
    model_name     VARCHAR(100)  NOT NULL COMMENT '模型名称',
    parent_company VARCHAR(100)  NOT NULL COMMENT '母公司/开发商',
    country        VARCHAR(50)   NOT NULL COMMENT '国家/地区',
    release_date   DATE          NULL     COMMENT '发布日期',
    category       VARCHAR(50)   NULL     COMMENT 'model-release-intl / model-release-cn',
    benchmarks     JSON          NULL     COMMENT '跑分记录：[{benchmark, score}, ...]',
    summary        TEXT          NULL     COMMENT '简介',
    source         VARCHAR(100)  NULL     COMMENT '来源媒体',
    url            VARCHAR(500)  NULL     COMMENT '来源链接',
    created_at     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_models_company (parent_company),
    KEY idx_models_country (country),
    KEY idx_models_date (release_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------------
-- 2. 纳斯达克指数表：近 5 年点位（日线 OHLCV）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS nasdaq_index (
    id          INT PRIMARY KEY AUTO_INCREMENT,
    trade_date  DATE           NOT NULL COMMENT '交易日期',
    close_price DECIMAL(12,2)  NOT NULL COMMENT '收盘点位',
    open_price  DECIMAL(12,2)  NULL     COMMENT '开盘点位',
    high_price  DECIMAL(12,2)  NULL     COMMENT '最高点位',
    low_price   DECIMAL(12,2)  NULL     COMMENT '最低点位',
    volume      BIGINT         NULL     COMMENT '成交量',
    source      VARCHAR(100)   NULL     COMMENT '数据来源',
    created_at  DATETIME       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_nasdaq_date (trade_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------------
-- 3. 美国科技界名人公开言论表（马斯克/黄仁勋/扎克伯格等）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS figure_statements (
    id             INT PRIMARY KEY AUTO_INCREMENT,
    person         VARCHAR(100) NOT NULL COMMENT '人物中文名',
    english_name   VARCHAR(100) NULL     COMMENT '英文名',
    company        VARCHAR(100) NULL     COMMENT '所属公司',
    nationality    VARCHAR(50)  NULL     COMMENT '国籍',
    statement_date DATE         NULL     COMMENT '发言日期',
    channel        VARCHAR(50)  NULL     COMMENT '渠道（博客/社媒 / 媒体/公开言论）',
    summary        VARCHAR(500) NULL     COMMENT '观点一句话摘要',
    content        TEXT         NULL     COMMENT '发言正文/详情',
    source         VARCHAR(100) NULL     COMMENT '来源媒体',
    url            VARCHAR(500) NULL     COMMENT '来源链接',
    created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_figures_person (person),
    KEY idx_figures_date (statement_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""


def main() -> None:
    # 避免 Windows 控制台非 UTF-8 编码导致的中文乱码
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    model_rows = build_models()
    figure_rows = build_figures()
    nasdaq_rows, nasdaq_fetched = build_nasdaq()

    parts = [DDL.rstrip()]

    parts.append("\n-- 模型发布数据（%d 条）" % len(model_rows))
    parts.append(
        "INSERT INTO model_releases "
        "(model_name, parent_company, country, release_date, category, "
        "benchmarks, summary, source, url) VALUES"
    )
    parts.append(",\n".join(model_rows) + ";")

    parts.append("\n-- 纳斯达克近 5 年点位（%d 条，%s）"
                 % (len(nasdaq_rows), "Stooq 日线" if nasdaq_fetched else "新闻锚点回退"))
    parts.append(
        "INSERT INTO nasdaq_index "
        "(trade_date, close_price, open_price, high_price, low_price, volume, source) VALUES"
    )
    parts.append(",\n".join(nasdaq_rows) + ";")

    parts.append("\n-- 美国科技界名人言论（%d 条）" % len(figure_rows))
    parts.append(
        "INSERT INTO figure_statements "
        "(person, english_name, company, nationality, statement_date, channel, "
        "summary, content, source, url) VALUES"
    )
    parts.append(",\n".join(figure_rows) + ";")

    OUT.write_text("\n".join(parts) + "\n", encoding="utf-8")
    print(
        f"已生成 {OUT}\n"
        f"  model_releases: {len(model_rows)} 条\n"
        f"  nasdaq_index:    {len(nasdaq_rows)} 条（{'Stooq' if nasdaq_fetched else '回退锚点'}）\n"
        f"  figure_statements: {len(figure_rows)} 条"
    )


if __name__ == "__main__":
    main()
