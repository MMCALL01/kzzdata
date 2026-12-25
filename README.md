# A股可转债每日数据站

纯静态发布站：一个零外部依赖的 `index.html` + 每天一份规范化 JSON + 自动派生索引（`data/index.json`、`data/summary.json`）。

- **多指标趋势图**：从 `data/summary.json` 单次加载，支持 `总成交额 / 价格中位数 / 溢价率中位 / 双低中位 / 上涨占比 / 等权涨跌` 切换、近 30 日 / 90 日 / 1 年 / 全部区间切换、均值虚线参考、悬停查看数值、点击圆点直达对应交易日。
- **市场温度计与估值看板**：包含每日一句话复盘摘要（一键复制/分享链接）、成交额环比、涨跌家数情绪条、可点击联动筛选的价格区间分布图，以及双低前 10、低溢价前 10、低价前 10 与连续上榜徽标。
- **全市场检索、自选跟踪与单券详情**：支持全市场 300+ 转债搜索与快捷条件筛选（破面、双低、低溢价、负溢价）、本地浏览器自选跟踪、任意表头排序、CSV 导出、单券历史走势抽屉（附东方财富/集思录外链）与深浅色主题切换。
- **日期导航与发布校验门禁**：桌面端按月折叠并支持键盘 `←`/`→` 切换，移动端自动转为紧凑下拉栏；统一由 `publisher.py` 执行 schema 校验、数值精度舍入、幂等原子写入与派生索引重建，并配有 GitHub Actions 自动校验。

## 目录结构

- `index.html` — 页面与全部前端逻辑，零外部依赖
- `publisher.py` — 统一发布器、数据校验门禁与索引重建工具
- `build_day.py` — 把每日 CSV 转成规范化 JSON 并重建索引
- `import_html.py` — 从每日 HTML 报告解析 JSON 并重建索引
- `data/index.json` — 日期目录（派生制品，向后兼容），如 `["2026-12-10", ...]`
- `data/summary.json` — 每日汇总指标、内容哈希与更新时间（派生制品，供趋势图和缓存控制使用）
- `data/YYYY-MM-DD.json` — 每日指标、五张前 10 排行榜与元信息（`meta.updated_at`）
- `.github/workflows/validate.yml` — push / PR 自动跑单测与数据一致性校验
- `tests/test_publisher.py` — 发布链路与校验门禁单元测试

## 每天更新

### 方式一：从 CSV 构建

```bash
python3 build_day.py 2026-12-25 daily.csv
```

CSV 必要列：`代码, 名称, 状态, 收盘, 成交额, 振幅%, 涨跌幅%`（可选：`开盘, 最高, 最低, 昨收, 成交量, 一年涨跌幅%`）。

### 方式二：从每日 HTML 报告导入

```bash
python3 import_html.py upload.html             # 自动从文件名或正文「分析日期」识别日期
python3 import_html.py a.html b.html reports/  # 多文件/文件夹（含 .html/.htm）批量导入
python3 import_html.py history.zip             # zip 包批量导入
python3 import_html.py 2026-12-25 report.html  # 显式指定日期
```

表格优先按就近标题语义匹配五张排行榜，无标题时再按默认顺序回退。

## 校验与重建索引

发布前或手动删改 `data/` 文件后，可运行：

```bash
python3 publisher.py validate             # 校验全部 JSON、schema 及派生索引一致性
python3 publisher.py rebuild              # 从 data/YYYY-MM-DD.json 重建 index.json 和 summary.json
python3 publisher.py rebuild --normalize  # 重建并规范化历史文件格式与数值精度
python3 -m unittest discover -s tests -v  # 运行单元测试
```

## 公开部署（GitHub Pages）

1. 仓库 **Settings → Pages → Source** 选择 `main` 分支根目录。
2. 每日程序跑完后执行 `build_day.py`（或 `import_html.py`），再 `git add/commit/push`，GitHub Actions 会自动校验数据，Pages 自动发布更新。

## 本地预览

```bash
python3 -m http.server 8000
# 浏览器打开 http://localhost:8000
```
