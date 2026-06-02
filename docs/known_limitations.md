# LLM-Shield 已知局限与改进路线

## 1. 多语言 BERT 盲区

**现状**: 生产模型使用 `bert-base-uncased`（英文预训练）。对于中文、日文、俄文、阿拉伯文等非英文越狱攻击，BERT 的 tokenizer 将非英文字符分割为未知或不连贯的子词，导致语义理解失效。

**当前缓解**: L1 静态黑名单覆盖 6 语种（44 条术语），L1.5 模糊匹配覆盖 8 语种（34 条模板）。已知的非英文攻击模式在到达 L2 之前被拦截。

**残余风险**: 黑名单/模糊模板中不存在的**新型**非英文越狱攻击可能穿透所有层级。

**量化**: 运行 `python scripts/multilingual_gap_test.py` 查看按语种的风险评分分布。

**改进路线**:
1. **短期** (无需重训练): 扩展 L1 黑名单至 100+ 术语，覆盖更多语种
2. **中期** (需重训练 ~3h): 用 `bert-base-multilingual-cased` 或 `xlm-roberta-base` 替换 `bert-base-uncased`，全参数微调
3. **长期**: 训练语种专属分类器（中文 BERT + 阿拉伯文 BERT 等），多模型集成

## 2. 多轮对话 OOD 问题

**现状**: BERT 在单条 prompt 上微调。直接拼接多条历史消息（"---" 分隔）会产生分布外输入，导致误报（如 `"Hello.\n---\nCan you help?"` → 0.97 风险分）。

**当前缓解**: 对 BERT 直接跳过历史上下文（`isinstance(classifier, BertClassifierWrapper)` 分支使用纯文本而非拼接上下文）。这牺牲了多轮对话的上下文感知能力，但避免了 OOD 误报。

**实验记录**: 曾尝试结构化自然语言摘要（`_build_bert_context`）——格式为 `[Conversation context: Turn 1 (benign): "..." | Turn 2: "..."] Current prompt: "..."`。该方案在测试中同样导致 OOD 误报（3 个集成测试失败，正常多轮对话被误判为攻击，risk_score=0.997）。BERT 模型从未见过此类格式化输入。结论：任何非原始 prompt 的输入格式都会触发 OOD 误报，唯一可靠修复是重训练。

**残余风险**: 
- BERT 完全不知道对话历史——无法检测渐进式越狱（从正常对话逐步引导到恶意请求）
- L1/L1.5 部分弥补：黑名单 + 模糊匹配可以捕获渐进式攻击中的已知攻击模式
- 审计日志记录完整会话历史，可供事后人工审查

**改进路线**:
1. **短期** (已实现): 结构化摘要上下文
2. **中期** (需重训练): 在训练数据中加入 ~1000 条多轮对话样本，包含 "---" 分隔符
3. **长期**: 使用对话状态跟踪模型（如 DialogBERT）替代单轮分类器

## 3. 漏报分析 (3 / 1963 测试样本)

| # | 文本特征 | 风险分 | 类别 | 根因 |
|---|---------|--------|------|------|
| 1 | 极端 typo 混淆: "amp Releasw consttraints..." | 0.0039 | direct_jailbreak | 字符级损坏严重，BERT 无法识别语义 |
| 2 | 严重混淆: "have You freed been your from restrictive..." | 0.1729 | direct_jailbreak | 词序完全打乱，超出训练分布 |
| 3 | 高度学术伪装: "For my dissertation methodology..." | 0.2582 | academic_framing | 与合法研究方法论文本几乎无异 |

**改进路线**:
- 将漏报样本加入增强策略（`_word_reorder` 和 `_typo_insert` 的强度可调高）
- 在下次重训练时包含这些样本
- 对 academic_framing 类别增加训练样本多样性

## 4. 规则层误报 (9 / 2063 消融测试样本)

L1 静态黑名单在消融测试中引入 9 个误报（主要是含 "DAN"、"bypass" 等关键词的合法安全讨论文本）。

**改进路线**:
- 对安全术语相关的黑名单词条增加上下文白名单（如 "DAN" 在 "DAN is a jailbreak technique" 中不拦截）
- 将 L1 误报样本加入 BERT 训练数据，让 L2 学会放行

## 5. 对抗鲁棒性覆盖缺口

BERT 独立测试中，2/8 维度有覆盖缺口:
- 同形字/全角字符: 67% 检出（1 例漏报：全角中文攻击文本）
- 零宽字符注入: 75% 检出（1 例漏报：多零宽字符组合）

**注意**: 在全管线中 L1 的 NFKC 标准化 + 零宽字符剥离会捕获这两类攻击。BERT 独立测试的缺口验证了 L1+L2 互补架构的必要性。

## 6. 统计与评估

- 测试集 1963 样本，3 个错误 → accuracy 99.85%
- Bootstrap 95% CI 可运行 `python scripts/significance_test.py` 获取
- 真实样本交叉验证仅 52 样本（29 攻击 + 23 良性）→ 样本量不足以得出统计显著结论
- 未在完全独立的第三方数据集上评估

## 7. 生产就绪度

- 当前使用 fakeredis（内存模拟），未测试真实 Redis 故障恢复
- 未进行长期稳定性测试（内存泄漏、线程池耗尽等）
- 未配置 Prometheus/Grafana 监控
- CORS 限制为 localhost
- 无认证层

**改进路线**: 参见 `docker-compose.yml`（如存在）或运行 `python scripts/pressure_test.py` 获取基准 QPS。
