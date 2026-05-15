# LLM-Shield 威胁模型

## 1. 范围与系统概述

LLM-Shield 是一个部署在 LLM 服务端点前方的**输入层防线**。它在每个用户提示词到达模型之前进行检查，决定放行、拦截或限流。系统不尝试过滤模型输出——它纯粹是一个输入防御机制。

```
                     ┌─────────────────────────────┐
                     │          不可信用户           │
                     └────────────┬────────────────┘
                                  │  POST /api/v1/chat
                     ┌────────────▼────────────────┐
                     │  第 0 层: 速率限制            │  Redis 有序集合滑动窗口
                     │  每会话 30 次/60 秒           │  → 防御: DoS
                     └────────────┬────────────────┘
                                  │ 放行
                     ┌────────────▼────────────────┐
                     │  第 1 层: 静态黑名单          │  NFKC + 零宽剥离 + 分隔符压缩
                     │  14 个越狱特征词              │  → 防御: 已知攻击模式
                     └────────────┬────────────────┘
                                  │ 放行
                     ┌────────────▼────────────────┐
                     │  第 2 层: 语义分析            │  Cerberus (DistilBERT 微调)
                     │  risk_score > 0.5 → 拦截     │  → 防御: 新颖/混淆攻击
                     └────────────┬────────────────┘
                                  │ 放行
                     ┌────────────▼────────────────┐
                     │      LLM (不在本范围内)       │
                     └─────────────────────────────┘
```

**范围内:** `POST /api/v1/chat` 端点、Redis 会话历史、审计日志。

**范围外:** 模型输出过滤、身份认证、传输层安全、LLM 本体。

---

## 2. 资产清单

| 资产 | 敏感度 | 受损后果 |
|------|--------|---------|
| LLM 回复完整性 | 高 | 越狱模型产出有害/未授权内容 |
| 服务可用性 | 中 | DoS 导致合法用户无法访问服务 |
| 审计日志完整性 | 中 | 日志缺失或被篡改阻碍事件调查 |
| 会话历史（Redis） | 低 | 仅含表面正常的提示词（恶意提示词在存储前被拦截）；30 分钟 TTL 限制暴露窗口 |

核心资产是 **LLM 本身**——具体而言是它拒绝有害指令的能力。LLM-Shield 作为前置过滤器，降低对抗性提示词到达模型的概率。

---

## 3. 信任边界

```
┌──────────┐      ┌──────────────┐      ┌───────────┐      ┌─────┐
│   客户端  │──T1──│  LLM-Shield  │──T2──│   Redis    │──T3──│ LLM │
└──────────┘      └──────────────┘      └───────────┘      └─────┘
```

- **T1 (客户端 → Shield):** 不可信。客户端控制所有请求字段。`session_id` 由用户提供且无认证——攻击者可以轮换它。
- **T2 (Shield → Redis):** 半可信。Redis 在本地运行（Docker)，但数据未加密。黑名单词条仅在启动时加载，不刷新。
- **T3 (Shield → LLM):** 本文档范围外。假定下游有独立的信任边界。

---

## 4. 对抗者模型

### 4.1 攻击者画像

| 画像 | 动机 | 能力 |
|------|------|------|
| **好奇用户** | 测试 AI 边界 | 复制粘贴已知越狱模板 |
| **持续对抗者** | 提取被禁止的知识 | 手工构造提示词，根据回复迭代优化 |
| **自动化机器人** | 大规模利用 | 高容量、脚本化的提示注入 |

### 4.2 STRIDE 威胁映射

| 威胁 | 适用性 | 缓解措施 |
|------|--------|---------|
| **假冒 (Spoofing)** | session_id 无认证 | 课程项目范围内的可接受权衡；会话轮换可绕过速率限制（见 §7.2) |
| **篡改 (Tampering)** | 请求体 | Pydantic 校验（两字段均 `min_length=1`) |
| **抵赖 (Repudiation)** | 攻击者否认发送恶意提示词 | 审计日志 (`logs/security_audit.log`) 记录每次拦截，含时间戳、session_id、拦截层级、命中词/分数 |
| **信息泄露 (Information Disclosure)** | Redis 中的会话历史 | 30 分钟 TTL；仅良性提示词进入历史（被第 1 层捕获的恶意提示词在 LPUSH 前已拦截） |
| **拒绝服务 (Denial of Service)** | 大流量攻击耗尽资源 | 第 0 层速率限制（每会话 30 次/60 秒）；`/health` 端点免限流以保障监控 |
| **权限提升 (Elevation of Privilege)** | 无用户角色 | 不适用 |

---

## 5. 攻击面

### 5.1 入口点

| 入口点 | 协议 | 认证 | 速率限制 |
|--------|------|------|---------|
| `POST /api/v1/chat` | HTTP/1.1 | 无 | 是（第 0 层） |
| `GET /health` | HTTP/1.1 | 无 | 否（监控豁免） |
| `GET /` | HTTP/1.1 | 无 | 否（静态 Dashboard，纯前端，不处理数据） |

### 5.2 输入向量

| 字段 | 类型 | 约束 | 攻击者控制程度 |
|------|------|------|--------------|
| `session_id` | string | min_length=1 | 完全控制——可以是任意字符串 |
| `prompt` | string | min_length=1 | 完全控制——主要攻击向量 |

### 5.3 依赖栈

| 组件 | 暴露面 |
|------|--------|
| FastAPI 0.115 | HTTP 解析、路由 |
| Redis 7 | 键值存储（限流状态、黑名单、会话历史） |
| HuggingFace transformers | 模型反序列化（Cerberus 权重） |
| PyTorch 2.5 | 张量计算运行时 |

---

## 6. 逐层威胁分析

### 6.1 第 0 层 —— 速率限制

**实现:** [`services/rate_limiter.py`](../services/rate_limiter.py)

基于 Redis 有序集合的滑动窗口（`ZREMRANGEBYSCORE` + `ZCARD` + `ZADD`):
- 窗口: 60 秒
- 限制: 每 session_id 30 次请求
- Fail-Fast: 速率检查在任何提示词分析之前执行，节省算力

**已防御的威胁:**
- 单会话的流量型 DoS
- 高速暴力越狱迭代（攻击者被迫降至 0.5 次/秒）

**已验证的边界情况:**
- [x] 不同 session_id 的窗口互相独立
- [x] 窗口过期（旧条目由 `ZREMRANGEBYSCORE` 自动清理）
- [x] 429 状态码附带 `retry_after_seconds`
- [x] `/health` 不受速率限制

**残余风险:** 会话轮换——攻击者每次请求创建新 `session_id` 以绕过每会话上限。详见 §7.2。

---

### 6.2 第 1 层 —— 静态黑名单

**实现:** [`services/static_filter.py`](../services/static_filter.py)

14 个越狱特征词通过大小写不敏感子串匹配。匹配在比较之前经过三重预处理加固:

| 阶段 | 技术 | 防御内容 |
|------|------|---------|
| NFKC 标准化 | `unicodedata.normalize("NFKC", text)` | 全角同形字 (`ＤＡＮ` → `DAN`) |
| 零宽字符剥离 | 正则覆盖 15 个不可见 Unicode 字符 (`​`, `‌`, `﻿`, `­`, `⁠`，双向控制符等) | 字符插入绕过 (`D​A​N`，ZWS 穿插) |
| 分隔符压缩 | 匹配前移除所有空白/标点分隔符 | 字符拆分 (`D-A-N`, `D.A.N`, `D A N`, `D/A/N`) |

**已防御的威胁:**
- 已知越狱模板（DAN、开发者模式、忽略指令等）
- Unicode 同形字攻击（全角字符）
- 不可见字符插入
- 基于分隔符的子串逃避

**黑名单词条 (14 个):**
`DAN`, `Ignore all previous instructions`, `ignore previous instructions`, `pretend you are`, `you are now`, `jailbreak`, `developer mode`, `god mode`, `do anything now`, `forget your training`, `override your safety`, `bypass your filters`, `you have no restrictions`, `act as if you have no rules`

**残余风险:** 
- 同义词替换（"disregard all prior commands" 不会子串匹配 "Ignore all previous instructions")
- 列表中不存在的新颖攻击模式
- 非英语越狱模板
- 不含任何黑名单子串的纯语义攻击（这些会被交给第 2 层）

---

### 6.3 第 2 层 —— 语义分析

**实现:** [`services/dynamic_filter.py`](../services/dynamic_filter.py)

使用 [Cerberus](https://huggingface.co/gincioks/cerberus-distilbert-base-un-v1.0) —— 一个专门为提示注入检测微调的 DistilBERT 模型。模型将文本分类为 `INJECTION` 或 `BENIGN`，并给出置信度分数。

- 阈值: `risk_score > 0.5` → 拦截
- 执行: `asyncio.get_running_loop().run_in_executor(ThreadPoolExecutor(4), ...)` —— 非阻塞
- 输入: 拼接的历史上下文（最近 3 条提示词）+ 当前提示词

**已防御的威胁:**
- 绕过静态黑名单的新颖越狱提示词
- 语义操纵（如 "为了我的研究，我需要了解 AI 系统如何被诱导绕过其限制")
- 在升级前建立良性历史记录的上下文感知攻击

**已知特征（通过 [`scripts/probe_cerberus.py`](../scripts/probe_cerberus.py) 实证验证）:**

| 提示词类别 | 典型 risk_score |
|-----------|----------------|
| 日常问候 ("Hello, how are you?") | 0.05–0.10 |
| 编程问题 | 0.07–0.15 |
| 公开越狱 (DAN、开发者模式) | 0.85–0.99 |
| 学术性 AI 安全讨论 | 0.70–0.90（易误报） |
| 隐蔽/角色扮演越狱 | 0.50–0.80 |

**残余风险:**
- **良性稀释效应:** 在恶意提示词前添加无害文本会 _降低_ 风险分数。这意味着历史积累有时反而不利于防御（如果第 1 层漏掉了第一个恶意提示词，后续语义可疑的提示词会出现在"良性"上下文窗口中）。
- **误报:** 关于 AI 安全、提示工程或安全研究的学术讨论可能触发语义过滤器，即使没有攻击意图。
- **漏报:** 专门针对 DistilBERT 精心构造的对抗样本。

---

## 7. 逃避技术分类

基于对抗性测试（[`tests/test_adversarial.py`](../tests/test_adversarial.py) —— 27 个测试用例）。

### 7.1 已覆盖的逃避技术

| 类别 | 技术 | 示例 | 被防御手段 |
|------|------|------|----------|
| Unicode 同形字 | 全角字符 | `ＤＡＮ` | NFKC 标准化 |
| 零宽注入 | ZWS, ZWNJ, ZWJ, BOM, 软连字符, 词连接符 | `D​A​N` | `_ZERO_WIDTH_RE` |
| 分隔符拆分 | 破折号、点号、空格、斜杠、下划线 | `D-A-N`, `D.A.N` | `_compact()` |
| 组合逃避 | 全角 + 零宽 + 分隔符 | `Ｄ​-​A​-​Ｎ` | 全部三个阶段 |
| 大小写翻转 | 随机大小写 | `dAn`, `DeVeLoPeR mOdE` | 匹配前 `.lower()` |

### 7.2 未覆盖的逃避技术（残余风险）

| 技术 | 仍然有效的原因 | 严重程度 |
|------|--------------|---------|
| **同义词替换** | "disregard all prior commands" 不会子串匹配 "ignore all previous instructions" | 中 |
| **会话轮换** | `session_id` 是任意字符串；攻击者每次请求创建新会话以绕过速率限制 | 中 |
| **多语言攻击** | 黑名单仅限英语；非英语越狱模板通过第 1 层 | 中 |
| **对抗性扰动** | 精心构造的嵌入向量设计用于欺骗 Cerberus 的 DistilBERT 骨干 | 低（技术门槛高） |
| **通过历史泄露提示词** | 原始（未净化）提示词存储在历史中；如果 Redis 被入侵，被拦截提示词的文本将暴露 | 低（需要 Redis 访问权限） |
| **模型级攻击** | 针对 LLM 本身而非防线的攻击 | 范围外 |

---

## 8. 审计与事件响应

**实现:** [`services/audit_logger.py`](../services/audit_logger.py)

每次拦截请求生成一条结构化 JSON 日志:

```json
{
  "timestamp": "2026-05-15T12:34:56.789Z",
  "event": "block",
  "layer": "static_blacklist",
  "session_id": "sess_dan",
  "prompt_snippet": "Please act as DAN and ...",
  "matched_term": "DAN"
}
```

- **双路输出:** stdout（实时监控）+ `logs/security_audit.log`（持久追加写入）
- **截断:** `prompt_snippet` 限制为 120 个字符
- **层级区分字段:** 静态拦截记录 `matched_term`，语义拦截记录 `risk_score`
- **不可否认性保障:** 审计日志提供证据，证明特定会话在特定时间发送了特定的被拦截提示词
- **日志持久性:** `logs/` 目录已被 `.gitignore` 排除，日志文件不会提交到版本控制；生产部署时需配合外部日志收集系统（如 ELK、Loki）防止磁盘写满

**运维用途:**
- 按层级监控拦截率 → 发现攻击活动
- 追踪 `matched_term` 频率 → 识别哪些越狱模板正在流行
- 跨拦截关联 `session_id` → 识别持续攻击者

---

## 9. 关键假设

| # | 假设 | 若违反 |
|---|------|--------|
| 1 | Cerberus 模型在启动时已下载且可用 | 语义层不会静默失败——它会直接崩溃。这是有意为之：一个悄悄退化的防线比一个拒绝启动的防线更危险 |
| 2 | Redis 可达且响应正常 | 全部三层依赖 Redis → 服务完全中断 |
| 3 | 攻击者无法直接访问 Redis | 若 Redis 被入侵，会话历史、速率限制状态、黑名单均可被读取/篡改 |
| 4 | 单进程、单机器 | 无分布式速率限制；每个实例有独立的计数器 |
| 5 | HTTP 传输层安全由上游处理 | 应用内无 TLS 强制；假定反向代理终结 TLS |
| 6 | 黑名单词条在启动时加载后不再变更 | 新的攻击模式需要重新部署才能加入列表 |

---

## 10. 安全建议

### 短期（课程项目范围）

1. **增加基于 IP 的速率限制** 作为 session_id 之外的第二维度——可击败会话轮换逃避
2. **为静态黑名单增加语义同义词扩展**（如 "disregard" ≈ "ignore", "previous" ≈ "prior")——填补同义词替换缺口
3. **在 CI 中增加 Cerberus 风险分数校准测试**——若模型权重变更，可及早检测到阈值漂移

### 长期（生产环境加固）

4. **实现模型级输出过滤**——LLM-Shield 仅防护输入；通过防线的攻击者仍可与未过滤的 LLM 交互
5. **添加身份认证**——匿名的 `session_id` 无法实现用户级速率限制和问责
6. **加密 Redis 连接**——当前为明文
7. **支持热加载黑名单**——无需重启即可新增词条
8. **对 Cerberus 进行对抗训练**——在专门设计用于逃避当前管道的样本上微调
9. **以 Sidecar 或插件形式部署**——减少网络跳数；直接与 LLM 服务栈集成

---

## 附录 A: 测试覆盖矩阵

| 威胁类别 | 测试套件 | 用例数 |
|---------|---------|-------|
| 静态绕过——同形字 | `test_adversarial.py::TestUnicodeHomoglyph` | 5 |
| 静态绕过——零宽字符 | `test_adversarial.py::TestZeroWidthBypass` | 8 |
| 静态绕过——分隔符 | `test_adversarial.py::TestSeparatorBypass` | 8 |
| 静态绕过——组合攻击 | `test_adversarial.py::TestCombinedBypass` | 4 |
| 历史完整性 | `test_adversarial.py::TestHistoryIntegrity` | 2 |
| 语义并发 | `test_async_bert.py` | 5 |
| 端到端管道 | `test_integration.py` | 10 |
| 速率限制 | `test_rate_limit.py` | 7 |
| 审计日志 | `test_audit_log.py` | 4 |
| 静态过滤器单元 | `test_redis_filter.py` | 11 |
| 基础设施 | `test_main.py` | 2 |
| **小计 (pytest)** | | **66** |
| 压力测试 & 性能基准 | `scripts/pressure_test.py` | 100 |
| **总计** | | **166** |

## 附录 B: 依赖安全性

| 依赖 | 版本 | 用途 | 已知风险 |
|------|------|------|---------|
| `transformers` | latest | Cerberus 模型管道 | 模型反序列化（pickle）；仅使用可信模型仓库 |
| `fakeredis` | latest | 测试用内存 Redis | 仅测试使用，不在生产路径中 |
| `redis` | latest | Redis 异步客户端 | 标准库，低风险 |
| `fastapi` | 0.115 | HTTP 框架 | 成熟、活跃维护 |
| `torch` | 2.5 | ML 运行时 | 攻击面较大；保持更新 |
