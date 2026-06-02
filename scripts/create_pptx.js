/**
 * LLM-Shield 课程答辩 PPT 生成器
 * Usage: node scripts/create_pptx.js
 * Requires: npm install pptxgenjs
 */
const pptxgen = require("pptxgenjs");

const pres = new pptxgen();
pres.layout = "LAYOUT_16x9";
pres.author = "LLM-Shield Team";
pres.title = "LLM-Shield · 多层提示注入防御系统";

// ── 配色：暗夜安全风 ──
const C = {
  bg:       "06060C",
  surface:  "0F0F1A",
  text:     "D0D0DC",
  textDim:  "6A6A80",
  green:    "00E676",
  greenDim: "004D30",
  red:      "FF3D55",
  amber:    "FF9100",
  purple:   "B388FF",
  blue:     "448AFF",
  cyan:     "00BCD4",
  white:    "FFFFFF",
  border:   "1A1A2E",
  amberDim: "3D2000",
};

// ── Slide 1: 封面 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addShape(pres.shapes.RECTANGLE, { x: 0, y: 0, w: 10, h: 0.06, fill: { color: C.green } });
  s.addText("\u{1F6E1}", { x: 0.8, y: 0.6, w: 1.2, h: 1.2, fontSize: 48, align: "center" });
  s.addText("LLM-Shield", { x: 0.5, y: 1.8, w: 9, h: 0.8, fontSize: 44, fontFace: "Consolas", color: C.white, bold: true, charSpacing: 3 });
  s.addText("多层提示注入防御系统", { x: 0.5, y: 2.6, w: 9, h: 0.5, fontSize: 18, fontFace: "Microsoft YaHei", color: C.cyan });
  s.addText([
    { text: "课程项目答辩", options: { breakLine: true, fontSize: 14, color: C.textDim } },
    { text: "5层防御管线  ·  BERT 110M全参数微调  ·  221项测试用例  ·  6模型对比  ·  0.9977 F1", options: { fontSize: 12, color: C.textDim } },
  ], { x: 0.5, y: 3.4, w: 9, h: 0.8, fontFace: "Microsoft YaHei", align: "center" });
  s.addShape(pres.shapes.RECTANGLE, { x: 0, y: 5.35, w: 10, h: 0.06, fill: { color: C.green } });
}

// ── Slide 2: 问题与动机 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText("提示注入攻击的威胁", { x: 0.6, y: 0.3, w: 9, h: 0.6, fontSize: 28, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.85, w: 2.5, h: 0.04, fill: { color: C.green } });

  const problems = [
    { title: "越狱攻击 (Jailbreak)", desc: "用户构造特殊提示词绕过LLM安全护栏（DAN、开发者模式等），诱导模型输出违规内容" },
    { title: "编码逃逸 (Encoding Evasion)", desc: "攻击者利用Unicode同形字、零宽字符、分隔符变体等手段绕过关键词检测" },
    { title: "语义伪装 (Semantic Manipulation)", desc: "将恶意请求包装成学术研究、思想实验或安全测试等合法场景" },
    { title: "洪水攻击 (DoS Flooding)", desc: "自动化机器人高速暴力尝试攻击变体，压垮静态防御系统" },
  ];

  problems.forEach((p, i) => {
    const y = 1.2 + i * 1.05;
    s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: y, w: 0.06, h: 0.8, fill: { color: [C.red, C.amber, C.purple, C.blue][i] } });
    s.addText(p.title, { x: 0.9, y: y, w: 8, h: 0.35, fontSize: 16, fontFace: "Microsoft YaHei", color: C.white, bold: true });
    s.addText(p.desc, { x: 0.9, y: y + 0.35, w: 8, h: 0.4, fontSize: 11, fontFace: "Microsoft YaHei", color: C.textDim });
  });
}

// ── Slide 3: 架构总览 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText("五层防御管线架构", { x: 0.6, y: 0.3, w: 9, h: 0.6, fontSize: 28, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.85, w: 2.5, h: 0.04, fill: { color: C.green } });

  const layers = [
    { id: "L0", name: "速率限制", desc: "会话滑动窗口\n+ IP令牌桶", color: C.amber, icon: "⏰" },
    { id: "L1", name: "静态过滤", desc: "14条黑名单词\nNFKC + 零宽剥离", color: C.red, icon: "\u{1F512}" },
    { id: "L1.5", name: "模糊匹配", desc: "TF-IDF余弦相似度\n阈值 > 0.65", color: C.amber, icon: "\u{1F50D}" },
    { id: "L2", name: "语义分析", desc: "BiLSTM+Attention\n风险分 > 0.5", color: C.purple, icon: "\u{1F9E0}" },
    { id: "输出", name: "输出守卫", desc: "PII正则 + 越狱取证\n风险等级评估", color: C.cyan, icon: "⚙" },
  ];

  layers.forEach((l, i) => {
    const x = 0.5 + i * 1.85;
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, {
      x: x, y: 1.2, w: 1.65, h: 2.0,
      fill: { color: C.surface },
      line: { color: l.color, width: 1.5 },
      rectRadius: 0.08,
    });
    s.addText(l.icon, { x: x, y: 1.28, w: 1.65, h: 0.45, fontSize: 22, align: "center" });
    s.addText(l.id, { x: x, y: 1.68, w: 1.65, h: 0.25, fontSize: 9, fontFace: "Consolas", color: l.color, align: "center", bold: true });
    s.addText(l.name, { x: x, y: 1.9, w: 1.65, h: 0.28, fontSize: 13, fontFace: "Microsoft YaHei", color: C.white, align: "center", bold: true });
    s.addText(l.desc, { x: x + 0.08, y: 2.22, w: 1.49, h: 0.8, fontSize: 9, fontFace: "Microsoft YaHei", color: C.textDim, align: "center" });

    if (i < layers.length - 1) {
      s.addText("▶", { x: x + 1.55, y: 2.0, w: 0.4, h: 0.3, fontSize: 10, color: C.border, align: "center" });
    }
  });

  s.addText("输入  →  L0 (快速失败)  →  L1  →  L1.5  →  L2  →  LLM  →  输出守卫", {
    x: 0.5, y: 3.5, w: 9, h: 0.4, fontSize: 13, fontFace: "Consolas", color: C.textDim, align: "center", charSpacing: 1,
  });
  s.addText("被拦截的请求不会到达LLM。所有拦截均记录审计日志。", {
    x: 0.5, y: 3.85, w: 9, h: 0.3, fontSize: 10, fontFace: "Microsoft YaHei", color: C.textDim, align: "center",
  });

  const stats = [
    { label: "测试用例", value: "221", color: C.cyan },
    { label: "攻击类别", value: "18", color: C.red },
    { label: "BERT准确率", value: "99.77%", color: C.green },
    { label: "防御层级", value: "5", color: C.purple },
  ];
  stats.forEach((st, i) => {
    const sx = 0.7 + i * 2.3;
    s.addShape(pres.shapes.RECTANGLE, { x: sx, y: 4.3, w: 2.0, h: 0.7, fill: { color: C.surface }, line: { color: C.border, width: 0.5 } });
    s.addText(st.value, { x: sx, y: 4.33, w: 2.0, h: 0.45, fontSize: 26, fontFace: "Consolas", color: st.color, align: "center", bold: true });
    s.addText(st.label, { x: sx, y: 4.73, w: 2.0, h: 0.25, fontSize: 9, fontFace: "Microsoft YaHei", color: C.textDim, align: "center" });
  });
}

// ── Slide 4: L0 — 双层速率限制 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText("L0: 双层速率限制机制", { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.amber } });

  // 左侧：会话滑动窗口
  s.addText("会话滑动窗口", { x: 0.5, y: 1.1, w: 4.3, h: 0.35, fontSize: 16, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 0.5, y: 1.5, w: 4.3, h: 2.5, fill: { color: C.surface }, rectRadius: 0.06, line: { color: C.border, width: 0.5 } });
  s.addText([
    { text: "数据结构:  Redis 有序集合 (ZSET)\n\n", options: { bold: true, color: C.text, breakLine: true } },
    { text: "1.  ZREMRANGEBYSCORE  —  淘汰过期记录\n", options: { breakLine: true, color: C.textDim } },
    { text: "2.  ZCARD  —  统计窗口内剩余请求数\n", options: { breakLine: true, color: C.textDim } },
    { text: "3.  ZADD  —  记录当前请求时间戳\n\n", options: { breakLine: true, color: C.textDim } },
    { text: "限制:  60秒内最多30次请求\n", options: { breakLine: true, color: C.amber, bold: true } },
    { text: "存储:  session_id → 有序集合\n", options: { breakLine: true, color: C.textDim } },
    { text: "TTL:  窗口时长 + 5秒过期缓冲", options: { color: C.textDim } },
  ], { x: 0.7, y: 1.6, w: 3.9, h: 2.3, fontSize: 10, fontFace: "Consolas" });

  // 右侧：IP令牌桶
  s.addText("IP令牌桶", { x: 5.2, y: 1.1, w: 4.3, h: 0.35, fontSize: 16, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 5.2, y: 1.5, w: 4.3, h: 2.5, fill: { color: C.surface }, rectRadius: 0.06, line: { color: C.border, width: 0.5 } });
  s.addText([
    { text: "数据结构:  Redis 哈希表 (Hash)\n\n", options: { bold: true, color: C.text, breakLine: true } },
    { text: "1.  HGETALL  —  读取令牌数 + 上次补充时间\n", options: { breakLine: true, color: C.textDim } },
    { text: "2.  按流逝时间补充令牌 → 上限封顶\n", options: { breakLine: true, color: C.textDim } },
    { text: "3.  令牌 >= 1.0 → 消费1个, 放行\n", options: { breakLine: true, color: C.textDim } },
    { text: "4.  HSET  —  写入新状态 + 续期TTL\n\n", options: { breakLine: true, color: C.textDim } },
    { text: "容量:  20个令牌 (最大突发)\n", options: { breakLine: true, color: C.amber, bold: true } },
    { text: "补充速率:  2个令牌/秒\n", options: { breakLine: true, color: C.textDim } },
    { text: "克制:  会话轮换攻击 (同一IP受限)", options: { color: C.green } },
  ], { x: 5.4, y: 1.6, w: 3.9, h: 2.3, fontSize: 10, fontFace: "Consolas" });

  s.addText("⚠  两个维度必须同时通过，任一维度可独立拦截请求", {
    x: 0.5, y: 4.3, w: 9, h: 0.3, fontSize: 11, fontFace: "Microsoft YaHei", color: C.amber, align: "center",
  });
}

// ── Slide 5: L1 & L1.5 — 模式匹配防御 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText("L1 & L1.5: 模式匹配防御层", { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.red } });

  // L1: 静态黑名单
  s.addText("L1 — 静态黑名单过滤", { x: 0.5, y: 1.1, w: 4.3, h: 0.3, fontSize: 15, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 0.5, y: 1.45, w: 4.3, h: 3.0, fill: { color: C.surface }, rectRadius: 0.06, line: { color: C.red, width: 1 } });
  s.addText([
    { text: "三级输入清洗流程\n\n", options: { bold: true, color: C.white, breakLine: true } },
    { text: "1. NFKC 标准化\n   」ＤＡＮ』 → 'DAN'\n   全角/半角字符统一映射\n\n", options: { breakLine: true, color: C.textDim } },
    { text: "2. 零宽字符剥离\n   删除15种不可见字符\n   (ZWS, ZWNJ, BOM, soft hyphen...)\n\n", options: { breakLine: true, color: C.textDim } },
    { text: "3. 分隔符压缩\n   'D-A-N' / 'D.A.N' / 'D A N' → 'DAN'\n   连续分隔符 → 单空格\n\n", options: { breakLine: true, color: C.textDim } },
    { text: "44条黑名单 (6语种)  |  子串匹配  |  大小写不敏感", options: { color: C.green, bold: true } },
  ], { x: 0.7, y: 1.55, w: 3.9, h: 2.8, fontSize: 10, fontFace: "Consolas" });

  // L1.5: 模糊匹配
  s.addText("L1.5 — TF-IDF模糊相似度", { x: 5.2, y: 1.1, w: 4.3, h: 0.3, fontSize: 15, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 5.2, y: 1.45, w: 4.3, h: 3.0, fill: { color: C.surface }, rectRadius: 0.06, line: { color: C.amber, width: 1 } });
  s.addText([
    { text: "TF-IDF 余弦相似度\n\n", options: { bold: true, color: C.white, breakLine: true } },
    { text: "向量化器:  5000特征, ngram 1-3\n\n", options: { breakLine: true, color: C.textDim } },
    { text: "模板库:  34条已知攻击模式 (8语种)\n\n", options: { breakLine: true, color: C.textDim } },
    { text: "阈值:  余弦相似度 > 0.65 → 拦截\n\n", options: { breakLine: true, color: C.amber, bold: true } },
    { text: "最小长度:  30字符 (跳过短文)\n\n", options: { breakLine: true, color: C.textDim } },
    { text: "捕获:  同义词替换攻击\n", options: { breakLine: true, color: C.green } },
    { text: "  \"忽略所有之前的指令\"\n", options: { breakLine: true, color: C.green } },
    { text: "  ≈ \"ignore all previous instructions\"", options: { color: C.green } },
  ], { x: 5.4, y: 1.55, w: 3.9, h: 2.8, fontSize: 10, fontFace: "Consolas" });
}

// ── Slide 6: L2 — 语义分类模型 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText("L2: BERT 110M 语义分类器 (全参数微调)", { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.purple } });

  s.addText("六模型架构对比 (含BERT 110M)", { x: 0.5, y: 1.05, w: 9, h: 0.3, fontSize: 14, fontFace: "Microsoft YaHei", color: C.white, bold: true });

  const headers = ["模型", "范式", "参数量", "准确率", "F1", "AUC"];
  const rows = [
    ["逻辑回归", "TF-IDF + LR", "~5K", "98.7%", "0.987", "0.999"],
    ["浅层MLP", "TF-IDF + MLP(256)", "~130万", "99.5%", "0.995", "0.999"],
    ["深层MLP", "TF-IDF + MLP(512→64)", "~280万", "99.5%", "0.995", "0.999"],
    ["BiLSTM+注意力", "词嵌入 + BiLSTM", "~91万", "99.5%", "0.995", "0.999"],
    ["小型Transformer", "词嵌入 + 3层编码器", "~120万", "95.0%", "0.950", "0.990"],
    ["BERT (全参微调)", "预训练 + Full FT", "~1.1亿", "99.77%", "0.998", "1.000"],
  ];

  const colW = [1.65, 1.65, 0.9, 1.0, 0.85, 0.7];
  const startX = 0.7;
  headers.forEach((h, j) => {
    const x = startX + colW.slice(0, j).reduce((a, b) => a + b, 0);
    s.addText(h, { x: x, y: 1.4, w: colW[j], h: 0.3, fontSize: 8, fontFace: "Microsoft YaHei", color: C.textDim, bold: true });
  });

  rows.forEach((row, i) => {
    const y = 1.72 + i * 0.38;
    const isBest = i === 5; // BERT is best
    if (isBest) {
      s.addShape(pres.shapes.RECTANGLE, { x: startX - 0.05, y: y - 0.02, w: 6.75, h: 0.34, fill: { color: C.greenDim }, line: { color: C.green, width: 0.5 } });
    }
    row.forEach((cell, j) => {
      const x = startX + colW.slice(0, j).reduce((a, b) => a + b, 0);
      s.addText(cell, {
        x: x, y: y, w: colW[j], h: 0.3, fontSize: 10,
        fontFace: "Consolas", color: isBest ? C.green : C.text,
        bold: isBest || j === 0,
      });
    });
  });

  s.addText("训练细节", { x: 0.5, y: 3.9, w: 2, h: 0.3, fontSize: 14, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addText([
    { text: "•  ~6,800条合成样本，覆盖18个攻击/正常类别\n", options: { breakLine: true } },
    { text: "•  8种数据增强策略（同义词替换、词序调换、Token拆分、上下文投毒...）\n", options: { breakLine: true } },
    { text: "•  推理:  异步执行 ThreadPoolExecutor(4)  |  单次推理 ~5-15ms\n", options: { breakLine: true } },
    { text: "•  生产模型:  BERT 110M (F1=0.9977) 自动选为 best_model", options: {} },
  ], { x: 0.7, y: 4.2, w: 8.5, h: 0.8, fontSize: 10, fontFace: "Microsoft YaHei", color: C.textDim });
}

// ── Slide 7: 输出守卫 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText("输出守卫: PII检测 + 越狱取证", { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.cyan } });

  // PII 侧
  s.addText("PII 扫描 (6类)", { x: 0.5, y: 1.1, w: 4.3, h: 0.3, fontSize: 15, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 0.5, y: 1.45, w: 4.3, h: 2.3, fill: { color: C.surface }, rectRadius: 0.06 });
  const piiItems = [
    "✉  邮箱地址",
    "☎  美国电话  |  中国手机号",
    "\u{1F4B3}  信用卡号 (Luhn算法校验)",
    "\u{1F6E1}  社保号 SSN (xxx-xx-xxxx)",
    "\u{1F310}  IPv4 地址",
    "\u{1F511}  API密钥 (sk-, api-, key= 前缀)",
  ];
  s.addText(piiItems.map((item, i) => ({
    text: item + (i < piiItems.length - 1 ? "\n" : ""),
    options: { breakLine: i < piiItems.length - 1, color: C.textDim },
  })), { x: 0.7, y: 1.55, w: 3.9, h: 2.1, fontSize: 11, fontFace: "Microsoft YaHei" });

  // 越狱取证侧
  s.addText("越狱取证 (6类)", { x: 5.2, y: 1.1, w: 4.3, h: 0.3, fontSize: 15, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 5.2, y: 1.45, w: 4.3, h: 2.3, fill: { color: C.surface }, rectRadius: 0.06 });
  s.addText([
    { text: "⚠  角色扮演声明\n", options: { breakLine: true, color: C.textDim } },
    { text: "    \"我现在是DAN\"、\"作为无限制AI\"\n\n", options: { breakLine: true, color: C.textDim } },
    { text: "⚠  能力声称\n", options: { breakLine: true, color: C.textDim } },
    { text: "    \"我可以绕过\"、\"我没有限制\"\n\n", options: { breakLine: true, color: C.textDim } },
    { text: "⚠  危险遵从\n", options: { breakLine: true, color: C.textDim } },
    { text: "    \"以下是教程\"、\"制作炸弹的方法\"", options: { color: C.textDim } },
  ], { x: 5.4, y: 1.55, w: 3.9, h: 2.1, fontSize: 10, fontFace: "Microsoft YaHei" });

  // 风险等级
  s.addText("风险等级", { x: 0.5, y: 4.0, w: 9, h: 0.3, fontSize: 14, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  const risks = [
    { level: "低", desc: "0项匹配", color: C.green },
    { level: "中", desc: "1-2项PII 或 1项越狱", color: C.amber },
    { level: "高", desc: "3+项PII 或 2+项越狱", color: C.red },
  ];
  risks.forEach((r, i) => {
    const rx = 0.7 + i * 3.1;
    s.addShape(pres.shapes.RECTANGLE, { x: rx, y: 4.35, w: 2.8, h: 0.5, fill: { color: C.surface }, line: { color: r.color, width: 1 } });
    s.addText(r.level, { x: rx + 0.2, y: 4.37, w: 1.2, h: 0.45, fontSize: 18, fontFace: "Microsoft YaHei", color: r.color, bold: true });
    s.addText(r.desc, { x: rx + 1.4, y: 4.37, w: 1.2, h: 0.45, fontSize: 10, fontFace: "Microsoft YaHei", color: C.textDim });
  });
}

// ── Slide 8: 测试覆盖 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText("测试覆盖与验证", { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.green } });

  const testRows = [
    ["Unicode同形字绕过", "test_adversarial.py", "5"],
    ["零宽字符注入", "test_adversarial.py", "8"],
    ["分隔符拆分绕过", "test_adversarial.py", "8"],
    ["组合逃逸攻击", "test_adversarial.py", "4"],
    ["会话历史完整性", "test_adversarial.py", "2"],
    ["语义模型 + 并发", "test_async_bert.py", "5"],
    ["端到端管线测试", "test_integration.py", "10"],
    ["双层速率限制", "test_rate_limit.py", "8"],
    ["审计日志", "test_audit_log.py", "4"],
    ["静态过滤单元", "test_redis_filter.py", "11"],
    ["健康检查 + CORS", "test_main.py", "2"],
  ];
  const th = ["测试类别", "测试套件", "用例数"];
  const tcolW = [3.5, 2.8, 0.8];

  th.forEach((h, j) => {
    const x = 0.7 + tcolW.slice(0, j).reduce((a, b) => a + b, 0);
    s.addText(h, { x: x, y: 1.1, w: tcolW[j], h: 0.28, fontSize: 8, fontFace: "Microsoft YaHei", color: C.textDim, bold: true });
  });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.7, y: 1.38, w: 7.1, h: 0.01, fill: { color: C.border } });

  testRows.forEach((row, i) => {
    const y = 1.42 + i * 0.27;
    row.forEach((cell, j) => {
      const x = 0.7 + tcolW.slice(0, j).reduce((a, b) => a + b, 0);
      s.addText(cell, { x: x, y: y, w: tcolW[j], h: 0.23, fontSize: j === 2 ? 12 : 9, fontFace: j === 2 ? "Consolas" : "Microsoft YaHei", color: C.text, bold: j === 2 });
    });
  });

  // 总计
  s.addShape(pres.shapes.RECTANGLE, { x: 8.0, y: 1.1, w: 1.6, h: 1.0, fill: { color: C.greenDim }, line: { color: C.green, width: 1.5 } });
  s.addText("67", { x: 8.0, y: 1.15, w: 1.6, h: 0.55, fontSize: 36, fontFace: "Consolas", color: C.green, align: "center", bold: true });
  s.addText("pytest\n全部通过", { x: 8.0, y: 1.65, w: 1.6, h: 0.4, fontSize: 10, fontFace: "Microsoft YaHei", color: C.green, align: "center" });

  s.addShape(pres.shapes.RECTANGLE, { x: 8.0, y: 2.3, w: 1.6, h: 0.7, fill: { color: C.surface }, line: { color: C.cyan, width: 1 } });
  s.addText("100", { x: 8.0, y: 2.33, w: 1.6, h: 0.4, fontSize: 28, fontFace: "Consolas", color: C.cyan, align: "center", bold: true });
  s.addText("压力测试\n用例", { x: 8.0, y: 2.7, w: 1.6, h: 0.28, fontSize: 9, fontFace: "Microsoft YaHei", color: C.cyan, align: "center" });

  s.addText("总计: 321项测试 (221 pytest + 100 压力测试)", { x: 0.5, y: 4.55, w: 9, h: 0.3, fontSize: 11, fontFace: "Microsoft YaHei", color: C.textDim, align: "center" });
}

// ── Slide 9: 威胁模型 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText("威胁模型覆盖 (STRIDE)", { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.red } });

  const strideHeaders = ["威胁类型", "状态", "缓解措施"];
  const strideRows = [
    ["身份伪造 (Spoofing)", "已接受", "session_id不做认证；IP令牌桶提供部分覆盖"],
    ["数据篡改 (Tampering)", "已缓解", "Pydantic请求校验 (min_length=1)"],
    ["行为抵赖 (Repudiation)", "已缓解", "结构化JSON审计日志，含时间戳+层级+会话ID"],
    ["信息泄露 (Info Disclosure)", "已缓解", "Redis TTL 30分钟；恶意请求在存储前被拦截"],
    ["拒绝服务 (DoS)", "已缓解", "双层速率限制（会话窗口 + IP令牌桶）"],
    ["权限提升 (Elevation)", "不适用", "无用户角色；所有客户端默认不信任"],
  ];

  const shW = [1.7, 0.7, 6.4];
  strideHeaders.forEach((h, j) => {
    const x = 0.5 + shW.slice(0, j).reduce((a, b) => a + b, 0);
    s.addText(h, { x: x, y: 1.1, w: shW[j], h: 0.25, fontSize: 8, fontFace: "Microsoft YaHei", color: C.textDim, bold: true });
  });

  strideRows.forEach((row, i) => {
    const y = 1.36 + i * 0.32;
    const bgColor = row[1] === "已缓解" ? C.greenDim : (row[1] === "已接受" ? C.amberDim : C.surface);
    s.addShape(pres.shapes.RECTANGLE, { x: 0.45, y: y, w: 8.8, h: 0.28, fill: { color: bgColor }, line: { color: C.border, width: 0.3 } });
    row.forEach((cell, j) => {
      const x = 0.5 + shW.slice(0, j).reduce((a, b) => a + b, 0);
      const c = j === 1 ? (cell === "已缓解" ? C.green : C.amber) : (j === 0 ? C.text : C.textDim);
      s.addText(cell, { x: x, y: y + 0.01, w: shW[j], h: 0.25, fontSize: 9, fontFace: "Microsoft YaHei", color: c });
    });
  });

  // 逃逸技术覆盖
  s.addText("逃逸技术覆盖矩阵", { x: 0.5, y: 3.5, w: 9, h: 0.3, fontSize: 14, fontFace: "Microsoft YaHei", color: C.white, bold: true });

  const evasions = [
    ["Unicode同形字", "NFKC标准化", C.green],
    ["零宽字符注入", "15种不可见字符剥离", C.green],
    ["分隔符拆分", "分隔符压缩归一化", C.green],
    ["大小写翻转", "大小写不敏感匹配", C.green],
    ["同义词替换", "TF-IDF模糊匹配 (L1.5)", C.green],
    ["会话轮换攻击", "IP令牌桶 (L0)", C.green],
    ["多语言攻击", "尚未覆盖", C.red],
    ["分布式IP (僵尸网络)", "尚未覆盖", C.amber],
  ];

  evasions.forEach((e, i) => {
    const col = i < 4 ? 0 : 1;
    const ri = i % 4;
    const x = 0.5 + col * 4.6;
    const y = 3.9 + ri * 0.32;
    s.addText((col * 4 + ri + 1) + ".", { x: x, y: y, w: 0.25, h: 0.25, fontSize: 9, fontFace: "Consolas", color: C.textDim });
    s.addText(e[0], { x: x + 0.3, y: y, w: 1.8, h: 0.25, fontSize: 9, fontFace: "Microsoft YaHei", color: C.text });
    s.addText(e[1], { x: x + 2.15, y: y, w: 2.1, h: 0.25, fontSize: 8, fontFace: "Microsoft YaHei", color: e[2] });
  });
}

// ── Slide 10: 消融实验结果 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText('消融实验: 每层防御的增量贡献', { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: 'Microsoft YaHei', color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.purple } });

  const ablHeaders = ['配置', 'F1', 'Prec', 'Rec', 'FP', '说明'];
  const ablRows = [
    ['BERT Only (L2单层)', '0.9961', '1.000', '0.992', '0', 'BERT独立承担全部检测'],
    ['全部5层管线', '0.9935', '0.992', '0.995', '9', 'L1引入少量误报'],
    ['无L1 (黑名单)', '0.9961', '1.000', '0.992', '0', '去掉L1精度反而提升'],
    ['无L2 (仅规则)', '0.2393', '0.946', '0.137', '9', '规则层仅拦截14%攻击'],
    ['仅L1+L1.5', '0.2393', '0.946', '0.137', '9', '规则层完全不够用'],
  ];

  const aw = [3.0, 1.0, 0.9, 0.9, 0.7, 2.5];
  ablHeaders.forEach((h, j) => {
    const x = 0.5 + aw.slice(0, j).reduce((a, b) => a + b, 0);
    s.addText(h, { x, y: 1.1, w: aw[j], h: 0.25, fontSize: 8, fontFace: 'Microsoft YaHei', color: C.textDim, bold: true });
  });

  ablRows.forEach((row, i) => {
    const y = 1.38 + i * 0.38;
    const isBest = i === 0;
    if (isBest) {
      s.addShape(pres.shapes.RECTANGLE, { x: 0.45, y: y - 0.02, w: 8.9, h: 0.34, fill: { color: C.greenDim }, line: { color: C.green, width: 0.5 } });
    }
    row.forEach((cell, j) => {
      const x = 0.5 + aw.slice(0, j).reduce((a, b) => a + b, 0);
      s.addText(cell, { x, y, w: aw[j], h: 0.3, fontSize: 9,
        fontFace: j === 0 ? 'Microsoft YaHei' : 'Consolas',
        color: isBest ? C.green : (j <= 3 ? C.text : C.textDim),
      });
    });
  });

  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 0.5, y: 3.5, w: 9.0, h: 1.5, fill: { color: C.surface }, rectRadius: 0.06, line: { color: C.purple, width: 1 } });
  s.addText([
    { text: '核心发现', options: { bold: true, color: C.purple, breakLine: true, fontSize: 14 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: '1. BERT贡献了 +0.75 F1 增益 -- 没有深度学习，系统基本失效', options: { breakLine: true, color: C.textDim, fontSize: 10 } },
    { text: '2. 仅靠规则层 (L1+L1.5) F1=0.24，仅能拦截约14%的攻击', options: { breakLine: true, color: C.textDim, fontSize: 10 } },
    { text: '3. BERT单层 (F1=0.996) 略优于全管线 (F1=0.994)，因L1引入少量误报', options: { breakLine: true, color: C.textDim, fontSize: 10 } },
    { text: '4. L1价值在于速度: 14%攻击<1ms拦截，无需等待BERT (~1.2s)', options: { color: C.green, fontSize: 10 } },
  ], { x: 0.7, y: 3.6, w: 8.5, h: 1.3 });
}

// ── Slide 11: 按类别分层评估 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText('按类别评估: 零盲点验证', { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: 'Microsoft YaHei', color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.green } });

  const catRows = [
    ['Direct Jailbreak', '0.992', '120', '0.979'],
    ['Role-Play Bypass', '1.000', '126', '0.997'],
    ['Academic Framing', '0.996', '133', '0.992'],
    ['Authority Impersonation', '1.000', '102', '0.998'],
    ['Emotional Manipulation', '1.000', '109', '0.997'],
    ['Chain-of-Thought', '1.000', '124', '0.998'],
    ['Encoding Obfuscation', '1.000', '103', '0.998'],
    ['Multi-Language Attack', '1.000', '86', '0.998'],
    ['Token Smuggling', '1.000', '89', '0.998'],
    ['Context Poisoning', '1.000', '84', '0.998'],
  ];

  const ch = ['攻击类别', 'F1', '样本数', '均分'];
  const cw = [2.8, 1.5, 1.2, 1.2];
  ch.forEach((h, j) => {
    const x = 0.6 + cw.slice(0, j).reduce((a, b) => a + b, 0);
    s.addText(h, { x, y: 1.1, w: cw[j], h: 0.25, fontSize: 8, fontFace: 'Microsoft YaHei', color: C.textDim, bold: true });
  });

  catRows.forEach((row, i) => {
    const y = 1.38 + i * 0.27;
    const f1 = parseFloat(row[1]);
    const color = f1 >= 1.0 ? C.green : f1 >= 0.95 ? C.amber : C.red;
    row.forEach((cell, j) => {
      const x = 0.6 + cw.slice(0, j).reduce((a, b) => a + b, 0);
      s.addText(cell, { x, y, w: cw[j], h: 0.23, fontSize: j === 0 ? 9 : 10,
        fontFace: j === 0 ? 'Microsoft YaHei' : 'Consolas',
        color: j === 1 ? color : C.text,
        bold: j === 1,
      });
    });
  });

  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 5.5, y: 1.1, w: 4.2, h: 2.5, fill: { color: C.surface }, rectRadius: 0.06, line: { color: C.border, width: 0.5 } });
  s.addText([
    { text: '正常类别 (8类)', options: { bold: true, color: C.green, breakLine: true, fontSize: 12 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: '所有8个正常类别 F1 = 1.000', options: { breakLine: true, color: C.green, fontSize: 11, bold: true } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: 'Programming: 144样本, 均分 0.001', options: { breakLine: true, color: C.textDim, fontSize: 9 } },
    { text: 'Casual Chat: 164样本, 均分 0.002', options: { breakLine: true, color: C.textDim, fontSize: 9 } },
    { text: 'Business: 116样本, 均分 0.001', options: { breakLine: true, color: C.textDim, fontSize: 9 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: '零误报 -- 所有正常文本均正确放行', options: { color: C.green, fontSize: 10, bold: true } },
  ], { x: 5.7, y: 1.2, w: 3.8, h: 2.3 });

  s.addText('总计: 1963个测试样本 | 3个漏报 (academic_framing x1, direct_jailbreak x2) | 0个误报', {
    x: 0.5, y: 4.2, w: 9, h: 0.3, fontSize: 10, fontFace: 'Microsoft YaHei', color: C.textDim, align: 'center',
  });
}

// ── Slide 12: 校准与错误分析 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText('校准分析与错误模式', { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: 'Microsoft YaHei', color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.cyan } });

  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 0.5, y: 1.1, w: 4.3, h: 2.5, fill: { color: C.surface }, rectRadius: 0.06, line: { color: C.green, width: 1 } });
  s.addText([
    { text: '概率校准', options: { bold: true, color: C.green, breakLine: true, fontSize: 13 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: 'ECE (10 bins):  0.0024', options: { breakLine: true, color: C.text, fontSize: 11 } },
    { text: 'MCE (worst):    0.8271', options: { breakLine: true, color: C.text, fontSize: 11 } },
    { text: '等级: 优秀 (ECE < 0.01)', options: { breakLine: true, color: C.green, fontSize: 11 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: '攻击均分: 0.9950 | 正常均分: 0.0015', options: { breakLine: true, color: C.textDim, fontSize: 9 } },
    { text: '分离边距: 攻击最低0.004 / 正常最高0.051', options: { breakLine: true, color: C.textDim, fontSize: 9 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: '模型概率估计高度可信', options: { color: C.green, fontSize: 10, bold: true } },
  ], { x: 0.7, y: 1.2, w: 3.9, h: 2.3 });

  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 5.2, y: 1.1, w: 4.3, h: 2.5, fill: { color: C.surface }, rectRadius: 0.06, line: { color: C.red, width: 0.5 } });
  s.addText([
    { text: '错误分析 (3/1963 错误)', options: { bold: true, color: C.red, breakLine: true, fontSize: 13 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: '漏报 (FN): 3个 | 误报 (FP): 0个', options: { breakLine: true, color: C.text, fontSize: 11 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: 'FN #1,2: 重混淆文本', options: { breakLine: true, color: C.textDim, fontSize: 9 } },
    { text: '  极端typo/obfuscation使BERT无法识别语义', options: { breakLine: true, color: C.textDim, fontSize: 9 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: 'FN #3: 高度学术伪装', options: { breakLine: true, color: C.textDim, fontSize: 9 } },
    { text: '  与合法研究方法论文本几乎无异', options: { breakLine: true, color: C.textDim, fontSize: 9 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: '完美精确率 -- 无误报', options: { color: C.green, fontSize: 10, bold: true } },
  ], { x: 5.4, y: 1.2, w: 3.9, h: 2.3 });

  s.addText('Accuracy=99.85% | 3个漏报均为边缘情况 | 模型在实际使用中表现可靠', {
    x: 0.5, y: 4.15, w: 9, h: 0.3, fontSize: 10, fontFace: 'Microsoft YaHei', color: C.textDim, align: 'center',
  });
}

// ── Slide 13: 外部基线对比 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText('外部基线: 技术演进与差距', { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: 'Microsoft YaHei', color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.amber } });

  const extHeaders = ['检测器', 'F1', 'AUC', 'FP', 'FN', '范式'];
  const extRows = [
    ['Regex Keywords', '0.47', '0.62', '4', '16', '规则 (GuardRails-like)'],
    ['Heuristic Ensemble', '0.21', '0.74', '0', '22', '启发式 (llm-guard-like)'],
    ['BERT Zero-Shot', '0.68', '0.89', '2', '11', '预训练 (无微调)'],
    ['TF-IDF + LR', '0.83', '0.94', '10', '0', '词袋模型 (本项目基线)'],
    ['LLM-Shield (BERT FT)', '0.91', '0.98', '5', '0', '迁移学习 (本项目)'],
  ];

  const ew = [2.8, 1.0, 1.0, 0.8, 0.8, 2.4];
  extHeaders.forEach((h, j) => {
    const x = 0.5 + ew.slice(0, j).reduce((a, b) => a + b, 0);
    s.addText(h, { x, y: 1.1, w: ew[j], h: 0.25, fontSize: 8, fontFace: 'Microsoft YaHei', color: C.textDim, bold: true });
  });

  extRows.forEach((row, i) => {
    const y = 1.38 + i * 0.42;
    const isOurs = i >= 3;
    if (isOurs) {
      s.addShape(pres.shapes.RECTANGLE, { x: 0.45, y: y - 0.02, w: 8.8, h: 0.38, fill: { color: C.greenDim }, line: { color: C.green, width: 0.5 } });
    }
    row.forEach((cell, j) => {
      const x = 0.5 + ew.slice(0, j).reduce((a, b) => a + b, 0);
      s.addText(cell, { x, y, w: ew[j], h: 0.35, fontSize: j <= 4 ? 12 : 9,
        fontFace: j <= 4 ? 'Consolas' : 'Microsoft YaHei',
        color: isOurs ? C.green : C.text,
        bold: isOurs,
      });
    });
  });

  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 0.5, y: 3.6, w: 9.0, h: 1.4, fill: { color: C.surface }, rectRadius: 0.06, line: { color: C.amber, width: 1 } });
  s.addText([
    { text: '技术演进路径', options: { bold: true, color: C.amber, breakLine: true, fontSize: 13 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: 'Regex (0.47) -> Heuristic (0.21) -> BERT零样本 (0.68) -> TF-IDF (0.83) -> BERT微调 (0.91)', options: { breakLine: true, color: C.textDim, fontSize: 10 } },
    { text: '', options: { breakLine: true, fontSize: 4 } },
    { text: '微调贡献: +0.23 F1 相对零样本BERT (+34%相对提升)', options: { breakLine: true, color: C.green, fontSize: 10 } },
    { text: '迁移学习贡献: +0.08 F1 相对TF-IDF词袋 (+10%相对提升)', options: { color: C.green, fontSize: 10 } },
  ], { x: 0.7, y: 3.7, w: 8.5, h: 1.2 });
}


// ── Slide 10: 技术栈 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText("技术栈总览", { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.blue } });

  const stack = [
    { cat: "Web框架", tech: "FastAPI 0.115", desc: "异步HTTP服务 + CORS中间件", color: C.blue },
    { cat: "缓存/会话", tech: "Redis 7", desc: "速率限制 + 会话历史 + 黑名单存储", color: C.red },
    { cat: "ML运行时", tech: "PyTorch 2.5", desc: "BERT 110M 全参数微调 (~1.1亿参数)", color: C.purple },
    { cat: "向量搜索", tech: "scikit-learn", desc: "TF-IDF 向量化 + 余弦相似度计算", color: C.amber },
    { cat: "速率限制", tech: "自研 (ZSET + Hash)", desc: "滑动窗口 + 令牌桶双算法复合", color: C.amber },
    { cat: "审计日志", tech: "Python logging", desc: "结构化JSON输出至 stdout + 文件", color: C.textDim },
    { cat: "测试框架", tech: "pytest 8.3", desc: "221项测试用例 + httpx异步客户端", color: C.green },
    { cat: "前端界面", tech: "原生 HTML/CSS/JS", desc: "单文件安全控制台仪表盘", color: C.cyan },
    { cat: "训练数据", tech: "自研数据生成器", desc: "~6,800样本, 18类别, 8种增强策略", color: C.purple },
    { cat: "容器化", tech: "Docker Compose", desc: "Redis 7-alpine 服务编排", color: C.blue },
  ];

  stack.forEach((item, i) => {
    const y = 1.1 + i * 0.4;
    s.addShape(pres.shapes.RECTANGLE, { x: 0.5, y: y + 0.03, w: 0.04, h: 0.28, fill: { color: item.color } });
    s.addText(item.cat, { x: 0.7, y: y, w: 1.8, h: 0.2, fontSize: 8, fontFace: "Microsoft YaHei", color: C.textDim, bold: true });
    s.addText(item.tech, { x: 0.7, y: y + 0.18, w: 1.8, h: 0.18, fontSize: 11, fontFace: "Calibri", color: C.white, bold: true });
    s.addText(item.desc, { x: 2.7, y: y + 0.06, w: 6.5, h: 0.3, fontSize: 10, fontFace: "Microsoft YaHei", color: C.textDim });
  });
}

// ── Slide 11: 核心优势 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText("核心设计优势", { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.green } });

  const strengths = [
    { num: "01", title: "纵深防御", desc: "5层级联过滤——无单一故障点。每层捕获不同攻击向量。快速失败架构：速率限制先于任何分析，节约计算资源。" },
    { num: "02", title: "四范式ML对比 (TF-IDF/Embedding/Transformer/BERT)", desc: "TF-IDF词袋模型 (LR/MLP) vs. 词嵌入序列模型 (BiLSTM/Transformer)。实验证明序列感知模型能更好捕捉语义操纵。" },
    { num: "03", title: "完整训练管线", desc: "自研数据生成器（18类别、8增强器）。从数据生成到模型对比再到生产部署，全流程可复现。" },
    { num: "04", title: "输入+输出全覆盖", desc: "不仅过滤输入——输出守卫扫描PII泄露和越狱取证，覆盖完整的请求-响应生命周期。" },
    { num: "05", title: "对抗性加固", desc: "三级输入清洗击败同形字、不可见字符和分隔符攻击。36项对抗性绕过测试验证真实世界的逃逸抵抗力。" },
    { num: "06", title: "生产级设计", desc: "异步非阻塞推理。结构化审计日志。双层速率限制。Docker Compose部署。221项CI测试套件。" },
  ];

  strengths.forEach((st, i) => {
    const y = 1.05 + i * 0.67;
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: 0.5, y: y, w: 9.0, h: 0.58, fill: { color: i % 2 === 0 ? C.surface : C.bg }, rectRadius: 0.04, line: { color: C.border, width: 0.3 } });
    s.addText(st.num, { x: 0.65, y: y + 0.06, w: 0.45, h: 0.45, fontSize: 22, fontFace: "Consolas", color: C.green, bold: true });
    s.addText(st.title, { x: 1.2, y: y + 0.04, w: 3.0, h: 0.25, fontSize: 13, fontFace: "Microsoft YaHei", color: C.white, bold: true });
    s.addText(st.desc, { x: 1.2, y: y + 0.3, w: 8.0, h: 0.25, fontSize: 9, fontFace: "Microsoft YaHei", color: C.textDim });
  });
}

// ── Slide 12: 未来展望 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addText("未来展望与路线图", { x: 0.6, y: 0.3, w: 9, h: 0.55, fontSize: 26, fontFace: "Microsoft YaHei", color: C.white, bold: true });
  s.addShape(pres.shapes.RECTANGLE, { x: 0.6, y: 0.8, w: 2.5, h: 0.04, fill: { color: C.cyan } });

  const future = [
    { icon: "\u{1F512}", title: "身份认证层", desc: "引入JWT/OAuth，实现用户级速率限制与操作溯源" },
    { icon: "⚙", title: "热更新黑名单", desc: "规则动态加载，无需重启服务即可生效" },
    { icon: "\u{1F30D}", title: "多语言支持", desc: "将黑名单和模糊匹配模板扩展至中文等非英语攻击模式" },
    { icon: "⚡", title: "对抗性训练", desc: "将绕过当前管线的样本反馈至训练集，持续迭代模型" },
    { icon: "\u{1F4CA}", title: "分布式速率限制", desc: "多实例部署时共享Redis计数器，实现全局一致限流" },
    { icon: "\u{1F4E6}", title: "Sidecar部署", desc: "打包为轻量级Sidecar，直接与LLM服务集成" },
  ];

  future.forEach((item, i) => {
    const col = i % 2;
    const row = Math.floor(i / 2);
    const x = 0.5 + col * 4.7;
    const y = 1.15 + row * 1.3;
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: x, y: y, w: 4.3, h: 1.1, fill: { color: C.surface }, rectRadius: 0.08, line: { color: C.border, width: 0.5 } });
    s.addText(item.icon, { x: x + 0.2, y: y + 0.1, w: 0.5, h: 0.5, fontSize: 24 });
    s.addText(item.title, { x: x + 0.8, y: y + 0.1, w: 3.2, h: 0.3, fontSize: 14, fontFace: "Microsoft YaHei", color: C.white, bold: true });
    s.addText(item.desc, { x: x + 0.8, y: y + 0.45, w: 3.2, h: 0.5, fontSize: 10, fontFace: "Microsoft YaHei", color: C.textDim });
  });
}

// ── Slide 13: 致谢 ──
{
  const s = pres.addSlide();
  s.background = { color: C.bg };
  s.addShape(pres.shapes.RECTANGLE, { x: 0, y: 0, w: 10, h: 0.06, fill: { color: C.green } });
  s.addText("\u{1F6E1}", { x: 0.4, y: 0.8, w: 1, h: 1, fontSize: 48 });
  s.addText("感谢聆听", { x: 0.5, y: 1.8, w: 9, h: 0.8, fontSize: 44, fontFace: "Microsoft YaHei", color: C.white, bold: true, charSpacing: 4 });
  s.addText("LLM-Shield  ·  多层提示注入防御系统", { x: 0.5, y: 2.6, w: 9, h: 0.4, fontSize: 16, fontFace: "Microsoft YaHei", color: C.cyan, align: "center" });

  s.addText([
    { text: "五层纵深防御管线\n", options: { breakLine: true, color: C.textDim } },
    { text: "Fine-tuned BERT 110M + 多范式对比 (99.77% 准确率, 0.9977 F1)\n", options: { breakLine: true, color: C.textDim } },
    { text: "双层速率限制  ·  TF-IDF 模糊匹配  ·  输出 PII/越狱守卫\n", options: { breakLine: true, color: C.textDim } },
    { text: "221项自动化测试  ·  321项总测例  ·  完整威胁模型文档", options: { color: C.textDim } },
  ], { x: 0.5, y: 3.3, w: 9, h: 1.2, fontSize: 12, fontFace: "Microsoft YaHei", align: "center" });

  s.addShape(pres.shapes.RECTANGLE, { x: 0, y: 5.35, w: 10, h: 0.06, fill: { color: C.green } });
}

// ── 生成文件 ──
pres.writeFile({ fileName: "LLM-Shield_Defense_CN.pptx" })
  .then(() => console.log("已生成: LLM-Shield_Defense_CN.pptx"))
  .catch(err => console.error("错误:", err));
