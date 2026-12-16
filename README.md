# A股可转债每日数据站（样稿）

静态网站：一个 `index.html`（含 JavaScript）+ 每天一个 JSON 数据文件。
左侧日期目录按月分组，可搜索日期；点任意一天看当天的指标卡、成交额图和排行榜。
手机端目录变横排、表格可横滑且代码列固定，成交额自动缩写为「亿/万」。

## 目录结构

- `index.html` — 页面与全部前端逻辑，无外部依赖
- `data/index.json` — 日期目录，如 `["2026-12-11", "2026-12-12"]`
- `data/YYYY-MM-DD.json` — 每天的数据（指标 + 五张前10表）
- `build_day.py` — 把每日 CSV 转成 JSON 并更新目录

## 每天更新

```bash
python3 build_day.py 2026-12-12 daily.csv
```

CSV 列名与现有报告一致：代码、名称、状态、开盘、最高、最低、收盘、成交量、成交额、振幅%、涨跌幅%、一年涨跌幅%。

## 公开部署（推荐 GitHub Pages，免费）

1. 在 GitHub 建一个公开仓库，把本目录文件推上去。
2. 仓库 Settings → Pages → Source 选 main 分支根目录。
3. 几分钟后得到 `https://<用户名>.github.io/<仓库名>/` 公开网址，可绑定自有域名。
4. 每日 Python 程序跑完后执行 build_day.py，再 `git add/commit/push`，网站自动更新；
   这一步可以写进每日程序末尾全自动完成，电脑不用一直开着——
   如果每日程序改到云端定时运行（如 GitHub Actions），连电脑都不用开机。

## 本地预览

```bash
cd kzz-site && python3 -m http.server 8000
# 浏览器打开 http://localhost:8000
```

## 从每日 HTML 报告导入

每日程序输出 HTML 时不用改程序、不用改文件名：`python3 import_html.py upload.html` 会从正文「分析日期」识别日期，解析指标与五张表生成当天 JSON 并更新目录（纯标准库）。历史文件可一次批量导入：`python3 import_html.py a.html b.html`、整个文件夹 `python3 import_html.py reports/`，或 zip 包 `python3 import_html.py history.zip`。
