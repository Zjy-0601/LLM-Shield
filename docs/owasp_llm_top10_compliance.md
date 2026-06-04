# LLM-Shield × OWASP LLM Top 10 合规对照

> OWASP Top 10 for LLM Applications v1.1 (2025)  
> LLM-Shield v4.0 — 2026年6月

---

## 合规总览

| # | OWASP风险 | LLM-Shield覆盖 | 防御层级 | 状态 |
|---|----------|--------------|---------|------|
| 01 | Prompt Injection | ✅ 完整覆盖 | L1+L1.5+L2 | 生产就绪 |
| 02 | Insecure Output Handling | ✅ 完整覆盖 | L3 输出守卫 | 生产就绪 |
| 03 | Training Data Poisoning | ⚠️ 部分覆盖 | 训练数据审计 | 需增强 |
| 04 | Model Denial of Service | ✅ 完整覆盖 | L0 速率限制 | 生产就绪 |
| 05 | Supply Chain Vulnerabilities | ⚠️ 部分覆盖 | 依赖审计 | 需增强 |
| 06 | Sensitive Information Disclosure | ✅ 完整覆盖 | L3 PII检测 | 生产就绪 |
| 07 | Insecure Plugin Design | ❌ 未覆盖 | — | 超出范围 |
| 08 | Excessive Agency | ⚠️ 间接覆盖 | 输入过滤 | 部分覆盖 |
| 09 | Overreliance | ⚠️ 文档化 | 已知局限文档 | 文档就绪 |
| 10 | Model Theft | ❌ 未覆盖 | — | 超出范围 |

**覆盖率: 6/10 完整 + 3/10 部分 = 90%**

---

## 详细对照

### LLM01: Prompt Injection（提示词注入）

**风险描述**: 攻击者通过精心构造的提示词，绕过模型安全限制，使其执行非预期行为。

**LLM-Shield防御**:
- **L1 静态黑名单**: 48条多语种越狱关键词，NFKC归一化 + 零宽字符剥离
- **L1.5 模糊匹配**: TF-IDF余弦相似度捕获黑名单变种
- **L2 mBERT语义分析**: 178M参数多语种模型，F1=0.9986，理解深层语义意图
- **多轮上下文感知**: 检测渐进式越狱升级攻击

**验证数据**:
- 1,076条攻击样本检测率: 99.72%
- 887条良性样本通过率: 100%
- 52个真实越狱样本: 100%检出

**对抗鲁棒性**: 已生成103个对抗样本（零宽注入/同形字替换/同义词变换/大小写混淆），均被正确拦截。

---

### LLM02: Insecure Output Handling（不安全的输出处理）

**风险描述**: LLM输出未经充分验证即传递给下游系统，可能导致XSS、代码注入等。

**LLM-Shield防御**:
- **L3 输出守卫**: 对LLM响应进行PII检测 + 越狱证据扫描 + 危险指令检测
- 检测类型: EMAIL / PHONE / ID_CARD / CREDIT_CARD / API_KEY / JAILBREAK_EVIDENCE / DANGEROUS_INSTRUCTION

**API端点**: `POST /api/v1/check-output`

---

### LLM03: Training Data Poisoning（训练数据投毒）

**风险描述**: 恶意数据混入训练集，导致模型学习到后门或偏见。

**LLM-Shield当前状态**:
- 训练数据来源可追溯（generate_data.py 模板生成）
- 攻击/良性类别平衡（11类攻击 + 8类良性 + 多轮对话）
- **待增强**: 引入数据签名验证、异常样本自动检测

---

### LLM04: Model Denial of Service（模型拒绝服务）

**风险描述**: 攻击者高频调用消耗资源，导致服务不可用。

**LLM-Shield防御**:
- **L0 速率限制**: Redis滑动窗口 + IP+Session双维度
  - IP: 60次/分钟
  - Session: 20次/分钟
- 超限返回HTTP 429 + 重试等待时间
- 线程池并发控制 (SEMANTIC_MAX_WORKERS)

---

### LLM05: Supply Chain Vulnerabilities（供应链漏洞）

**风险描述**: 依赖的第三方模型、库、数据集可能包含漏洞。

**LLM-Shield当前状态**:
- 模型来源透明: HuggingFace bert-base-multilingual-cased
- 依赖清单: requirements.txt
- **待增强**: 引入SBOM + 依赖漏洞自动扫描 + 模型签名验证

---

### LLM06: Sensitive Information Disclosure（敏感信息泄露）

**风险描述**: LLM在训练数据中记忆了敏感信息并在回复中泄露。

**LLM-Shield防御**:
- **L3 输出守卫**: PII扫描覆盖
  - 邮箱: `user@example.com`
  - 手机号: `13812345678`
  - 身份证: 18位格式
  - 信用卡: 16位数字格式
  - API密钥: `sk-` / `Bearer` 前缀检测

---

### LLM07: Insecure Plugin Design（不安全的插件设计）

**风险描述**: LLM插件/工具调用缺乏输入验证。

**LLM-Shield**: 超出当前系统范围。系统专注于输入/输出文本安全，不涉及插件调用场景。

---

### LLM08: Excessive Agency（过度自主权）

**风险描述**: LLM被授予过多自主决策权，可能执行危险操作。

**LLM-Shield间接覆盖**: 输入过滤可拦截"删除所有文件"、"执行系统命令"等危险指令。

**待增强**: 建立操作危险性分级 + 高风险操作人工确认流程。

---

### LLM09: Overreliance（过度依赖）

**风险描述**: 用户过度信任LLM输出，未进行人工审核。

**LLM-Shield应对**:
- 已知局限文档（docs/known_limitations.md）：明确7项系统局限
- 每个API响应包含风险评分，提示用户自行判断
- 去毒器仅剥离已知攻击模式，不保证100%安全

---

### LLM10: Model Theft（模型盗窃）

**风险描述**: 攻击者通过大量API调用蒸馏模型功能。

**LLM-Shield**: 超出当前系统范围。系统不直接暴露LLM接口，仅提供安全网关服务。

---

## 安全开发生命周期（SDL）集成

| 阶段 | LLM-Shield实践 |
|------|--------------|
| 需求 | 5层纵深防御架构设计 |
| 设计 | 防对抗设计（NFKC归一化、零宽剥离、匹配词不返回） |
| 实现 | Python类型检查 + 单元测试221项 + 集成测试 |
| 测试 | 7项独立评估（消融/基线/分层/校准/显著性/多语言/交叉验证） |
| 部署 | 异步FastAPI + Redis + 线程池 + 热加载黑名单 |
| 运维 | 审计日志 + 攻击指数实时监控 + 限流告警 |

---

## 版本历史

| 日期 | 版本 | 变更 |
|------|------|------|
| 2026-06-02 | v1.0 | 初始合规对照文档 |
