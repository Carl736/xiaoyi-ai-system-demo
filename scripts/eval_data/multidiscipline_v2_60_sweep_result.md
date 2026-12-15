# 检索层参数扫描结果

- 语料：`多学科真实文本语料-v2-完整版.pdf`
- document_id：`bfc02f25-c1ec-4a0f-86cf-6aeb9ce331e2`
- 教材所属 user_id：`8`
- 本库 chunk 总数：17226
- split：`tune`；计分题数：30
- anchor 未映射并跳过：0 题
- 执行：离线本地执行；实际耗时见命令行末尾（耗时不写入文件，以保持同结果文件可重复生成）。
- 检索链路：本地 Embedding → FAISS（阈值过滤）+ BM25 → 原项目 RRF（常数 60），不进入 Agent、降级或模型 API。
- A/B 选择规则：先比较 Recall@6，再比较 Recall@3；并列时 A 取较小 pool_mult，B 取最接近基线 0.25 的阈值。
- C 选择规则：比较各自返回 top_k 个结果时的 Recall@top_k；同值取较小 top_k。该指标对应实际返回给后续上下文的 chunk 数。

### 基线

| 配置 | Recall@3 | Recall@6 |
|---|---:|---:|
| 阈值=0.25, top_k=3, pool_mult=1 | 0.4333 | 0.5000 |

### 实验 A：候选池深度（只改变 pool_mult）

| 配置 | Recall@3 | Recall@6 |
|---|---:|---:|
| 阈值=0.25, top_k=3, pool_mult=1 | 0.4333 | 0.5000 |
| 阈值=0.25, top_k=3, pool_mult=4 | 0.4000 | 0.5000 |

A 胜者：`阈值=0.25, top_k=3, pool_mult=1`。

### 实验 B：向量相似度阈值（只改变 threshold）

| 配置 | Recall@3 | Recall@6 |
|---|---:|---:|
| 阈值=0.15, top_k=3, pool_mult=1 | 0.4333 | 0.5000 |
| 阈值=0.2, top_k=3, pool_mult=1 | 0.4333 | 0.5000 |
| 阈值=0.25, top_k=3, pool_mult=1 | 0.4333 | 0.5000 |
| 阈值=0.3, top_k=3, pool_mult=1 | 0.4333 | 0.5000 |
| 阈值=0.35, top_k=3, pool_mult=1 | 0.4333 | 0.5000 |

B 胜者：`阈值=0.25, top_k=3, pool_mult=1`。

### 实验 C：最终 top_k（只改变 top_k）

| 配置 | Recall@top_k（返回 top_k 个时的召回） | 平均实际返回 chunk 数 |
|---|---:|---:|
| 阈值=0.25, top_k=3, pool_mult=1 | 0.4333 | 3.00 |
| 阈值=0.25, top_k=5, pool_mult=1 | 0.5000 | 5.00 |
| 阈值=0.25, top_k=8, pool_mult=1 | 0.5333 | 8.00 |

C 胜者（当前离线最优候选）：`阈值=0.25, top_k=8, pool_mult=1`；最多返回 8 个 chunk，平均实际返回 8.00 个（上下文代价）。

## 每题明细

逐题完整排名及命中数见 [multidiscipline_v2_60_sweep_detail.json](multidiscipline_v2_60_sweep_detail.json)。

### <a id="q-01"></a>题 1：教材在“磁場”部分如何解释“永久磁铁”？

- Gold：`[17229]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[17229, 18883, 33509, 17237, 25640]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[17229, 18883, 33509, 17237, 25640]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[17229, 18883, 33509, 17237, 25640]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[17229, 18883, 33509, 17237, 25640]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-02"></a>题 2：教材中关于“X射线衍射”的这一部分主要说明什么？

- Gold：`[17568]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[17560, 17559, 19363, 23553, 17565, 17567]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[17560, 17559, 19363, 23553, 17565, 17567]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[17560, 17559, 19363, 23553, 17565, 17567]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[17560, 17559, 19363, 23553, 17565, 17567]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-03"></a>题 3：关于“杨氏模量”中的“计算”，教材给出了什么内容？

- Gold：`[17904]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[21890, 18064, 22206, 24628, 20825, 20827]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[21890, 18064, 22206, 24628, 20825, 20827]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[21890, 18064, 22206, 24628, 20825, 20827]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[21890, 18064, 22206, 24628, 20825, 20827]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-04"></a>题 4：教材在“對稱”部分如何解释“艺术和工艺的对称”？

- Gold：`[18242]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[21169, 18242, 20407, 19007, 19644, 20215]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[21169, 18242, 20407, 19007, 19644, 20215]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[21169, 18242, 20407, 19007, 19644, 20215]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[21169, 18242, 20407, 19007, 19644, 20215]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-05"></a>题 5：教材在“標準偏差”部分如何解释“正态分布的规则”？

- Gold：`[19927]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[19927, 27347, 29007]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[19927, 27347, 29007]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[19927, 27347, 29007]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[19927, 27347, 29007]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-06"></a>题 6：教材中关于“信賴平台模組”的这一部分主要说明什么？

- Gold：`[20256]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[20251, 21710, 20259, 21108, 20249]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[20251, 21710, 20259, 21108, 20249]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[20251, 21710, 20259, 21108, 20249]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[20251, 21710, 20259, 21108, 20249]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-07"></a>题 7：关于“Π演算”中的“扩展与变体”，教材给出了什么内容？

- Gold：`[20585]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[20590, 20583, 20585]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[20590, 20583, 20585]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[20590, 20583, 20585]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[20590, 20583, 20585]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-08"></a>题 8：教材在“极限保持函数”部分如何解释“概述”？

- Gold：`[20922]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[20922, 19827, 20603]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[20922, 19827, 20603]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[20922, 19827, 20603]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[20922, 19827, 20603]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-09"></a>题 9：教材在“羧酸”部分如何解释“化学性质”？

- Gold：`[22589]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[26929, 33509, 24359, 25640, 23164, 20215]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[26929, 33509, 24359, 25640, 23164, 20215]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[26929, 33509, 24359, 25640, 23164, 20215]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[26929, 33509, 24359, 25640, 23164, 20215]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-10"></a>题 10：教材中关于“核苷酸糖”的这一部分主要说明什么？

- Gold：`[22914]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[22911, 23185, 24769, 24604, 22915]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[22911, 23185, 24769, 24604, 22915]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[22911, 23185, 24769, 24604, 22915]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[22911, 23185, 24769, 24604, 22915]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-11"></a>题 11：关于“氧气中毒”中的“中枢神经系统毒性”，教材给出了什么内容？

- Gold：`[23244]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[23242, 25507, 23244, 25506, 23243]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[23242, 25507, 23244, 25506, 23243]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[23242, 25507, 23244, 25506, 23243]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[23242, 25507, 23244, 25506, 23243]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-12"></a>题 12：教材在“铝”部分如何解释“历史”？

- Gold：`[23571]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[23572, 33509, 24473, 32680, 18930, 20097]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[23572, 33509, 24473, 32680, 18930, 20097]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[23572, 33509, 24473, 32680, 18930, 20097]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[23572, 33509, 24473, 32680, 18930, 20097]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-13"></a>题 13：教材在“演化”部分如何解释“概述”？

- Gold：`[24859]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[24866, 24884, 24862, 25538, 30352, 20215]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[24866, 24884, 24862, 25538, 30352, 20215]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[24866, 24884, 24862, 25538, 30352, 20215]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[24866, 24884, 24862, 25538, 30352, 20215]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-14"></a>题 14：教材中关于“胚胎幹細胞”的这一部分主要说明什么？

- Gold：`[25183]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[25130, 25185, 25176, 25178, 25179]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[25130, 25185, 25176, 25178, 25179]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[25130, 25185, 25176, 25178, 25179]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[25130, 25185, 25176, 25178, 25179]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-15"></a>题 15：关于“埃謝櫛蠶屬”中的“分类史”，教材给出了什么内容？

- Gold：`[25512]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[28472, 18064, 26344, 24628, 28466, 26491]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[28472, 18064, 26344, 24628, 28466, 26491]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[28472, 18064, 26344, 24628, 28466, 26491]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[28472, 18064, 26344, 24628, 28466, 26491]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-16"></a>题 16：教材在“塊莖與塊根”部分如何解释“概述”？

- Gold：`[25831]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[25831, 25832, 25833]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[25831, 25832, 25833]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[25831, 25832, 25833]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[25831, 25832, 25833]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-17"></a>题 17：教材在“網際網路協議套組”部分如何解释“网络互连层”？

- Gold：`[27136]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[27136, 27127, 27131, 27130]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[27136, 27127, 27131, 27130]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[27136, 27127, 27131, 27130]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[27136, 27127, 27131, 27130]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-18"></a>题 18：教材中关于“控制字符”的这一部分主要说明什么？

- Gold：`[27473]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[27472, 33509, 27475, 18064, 28935]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[27472, 33509, 27475, 18064, 28935]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[27472, 33509, 27475, 18064, 28935]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[27472, 33509, 27475, 18064, 28935]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-19"></a>题 19：关于“任天堂DSi”中的“评价与影响”，教材给出了什么内容？

- Gold：`[27806]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[27806, 27791, 27805, 27793, 27804]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[27806, 27791, 27805, 27793, 27804]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[27806, 27791, 27805, 27793, 27804]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[27806, 27791, 27805, 27793, 27804]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-20"></a>题 20：教材在“埃瓦尔德求和”部分如何解释“推导”？

- Gold：`[28138]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[28138, 28136, 28139]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[28138, 28136, 28139]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[28138, 28136, 28139]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[28138, 28136, 28139]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-21"></a>题 21：教材在“火星”部分如何解释“近代”？

- Gold：`[29756]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[29756, 18502, 30353, 31183, 18750]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[29756, 18502, 30353, 31183, 18750]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[29756, 18502, 30353, 31183, 18750]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[29756, 18502, 30353, 31183, 18750]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-22"></a>题 22：教材中关于“小行星”的这一部分主要说明什么？

- Gold：`[29979]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[30696, 33509, 30419, 18064, 30870, 28935]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[30696, 33509, 30419, 18064, 30870, 28935]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[30696, 33509, 30419, 18064, 30870, 28935]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[30696, 33509, 30419, 18064, 30870, 28935]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-23"></a>题 23：关于“主序星”中的“演化轨迹”，教材给出了什么内容？

- Gold：`[30197]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[30359, 18064, 30185, 24628, 30862, 17977]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[30359, 18064, 30185, 24628, 30862, 17977]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[30359, 18064, 30185, 24628, 30862, 17977]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[30359, 18064, 30185, 24628, 30862, 17977]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-24"></a>题 24：教材在“温室效应”部分如何解释“历史”？

- Gold：`[31296]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[31296, 33509, 32537, 32680, 32533, 20097]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[31296, 33509, 32537, 32680, 32533, 20097]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[31296, 33509, 32537, 32680, 32533, 20097]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[31296, 33509, 32537, 32680, 32533, 20097]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-25"></a>题 25：教材中关于“地图投影”的这一部分主要说明什么？

- Gold：`[31516]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[32635, 33509, 31509, 18064, 31512, 28935]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[32635, 33509, 31509, 18064, 31512, 28935]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[32635, 33509, 31509, 18064, 31512, 28935]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[32635, 33509, 31509, 18064, 31512, 28935]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-26"></a>题 26：关于“污染避难所假说”中的“概述”，教材给出了什么内容？

- Gold：`[31736]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[31739, 31738, 26396, 18526, 31736]`；Recall@3 命中 0，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[31739, 31738, 26396, 18526, 31736]`；Recall@3 命中 0，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[31739, 31738, 26396, 18526, 31736]`；Recall@3 命中 0，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[31739, 31738, 26396, 18526, 31736]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-27"></a>题 27：教材在“关税”部分如何解释“概述”？

- Gold：`[32825]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[32826, 31737, 32825, 20825, 20215]`；Recall@3 命中 1，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[32826, 31737, 32825, 20825, 20215]`；Recall@3 命中 1，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[32826, 31737, 32825, 20825, 20215]`；Recall@3 命中 1，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[32826, 31737, 32825, 20825, 20215]`；Recall@top_k 命中 1，实际返回 3 个 chunk。

### <a id="q-28"></a>题 28：教材中关于“無政府資本主義”的这一部分主要说明什么？

- Gold：`[33018]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[33003, 33011, 33002, 33005, 33017, 33021]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[33003, 33011, 33002, 33005, 33017, 33021]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[33003, 33011, 33002, 33005, 33017, 33021]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[33003, 33011, 33002, 33005, 33017, 33021]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-29"></a>题 29：关于“盧德運動”中的“卢德主义的起源”，教材给出了什么内容？

- Gold：`[33212]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[33670, 33214, 32259, 33213, 33232, 33912]`；Recall@3 命中 0，Recall@6 命中 0。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[33670, 33214, 32259, 33213, 33232, 33912]`；Recall@3 命中 0，Recall@6 命中 0。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[33670, 33214, 32259, 33213, 33232, 33912]`；Recall@3 命中 0，Recall@6 命中 0。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[33670, 33214, 32259, 33213, 33232, 33912]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

### <a id="q-30"></a>题 30：教材在“最低工資”部分如何解释“澳门”？

- Gold：`[33408]`；明细文件：[JSON](multidiscipline_v2_60_sweep_detail.json)
- baseline / 阈值=0.25, top_k=3, pool_mult=1：排名 `[33407, 33344, 33406, 33408, 33411]`；Recall@3 命中 0，Recall@6 命中 1。
- A_pool_depth / 阈值=0.25, top_k=3, pool_mult=1：排名 `[33407, 33344, 33406, 33408, 33411]`；Recall@3 命中 0，Recall@6 命中 1。
- B_threshold / 阈值=0.15, top_k=3, pool_mult=1：排名 `[33407, 33344, 33406, 33408, 33411]`；Recall@3 命中 0，Recall@6 命中 1。
- C_top_k / 阈值=0.25, top_k=3, pool_mult=1：排名 `[33407, 33344, 33406, 33408, 33411]`；Recall@top_k 命中 0，实际返回 3 个 chunk。

## 附实验：双路消融（基线参数固定）

只切换参与排名的检索腿；单路按自身原始排名计分，融合按完整 RRF 排名计分。

| 检索方式 | Recall@3 | Recall@6 |
|---|---:|---:|
| 仅向量腿 | 0.2000 | 0.2000 |
| 仅 BM25 腿 | 0.4667 | 0.4667 |
| 双路 RRF 融合 | 0.4333 | 0.5000 |

## 基线与融合配置的意图分组 Recall

| 配置 | 意图 | 题数 | Recall@3 | Recall@6 |
|---|---|---:|---:|---:|
| 基线（双路融合） | 专有名词 | 14 | 0.7143 | 0.7857 |
| 基线（双路融合） | 意译改写 | 8 | 0.0000 | 0.0000 |
| 基线（双路融合） | 两者兼有 | 8 | 0.3750 | 0.5000 |
| 消融：双路 RRF 融合 | 专有名词 | 14 | 0.7143 | 0.7857 |
| 消融：双路 RRF 融合 | 意译改写 | 8 | 0.0000 | 0.0000 |
| 消融：双路 RRF 融合 | 两者兼有 | 8 | 0.3750 | 0.5000 |
