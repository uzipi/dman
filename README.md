# dman —— 多连接分段下载器

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/platform-Windows-lightgrey.svg)](https://www.microsoft.com/windows)

命令行 + 图形界面双版本。核心是 HTTP Range 分段请求、多连接并发拉取、
按偏移量写入、动态区间重划、断点续传。

![主界面](docs/screenshot-main.png)

## 特性

- **多连接并发** —— 把文件切成若干段，多条连接同时拉取，实测约为单连接的 2 倍速度
- **偏移写入** —— 各段直接写到文件的绝对位置，天然就位，无需事后合并
- **动态区间重划** —— 慢连接被实时抢走剩余区间，由空闲的快连接接手
- **断点续传** —— 进度落盘，中断后自动从断点继续
- **暂停 / 继续** —— 暂停保留进度，随时恢复
- **图形界面** —— 任务列表、托盘常驻、拖拽添加、右键菜单、实时日志
- **命令行** —— 支持批量下载、限速、代理开关

## 快速开始

### 图形界面（推荐）

```bash
pip install httpx PySide6
python -m dman.gui
```

或者直接运行打包好的 `dist/dman.exe`，无需安装 Python。

![添加任务](docs/screenshot-add-dialog.png)

界面功能：

1. **任务列表** —— 名称、大小、进度条、速度与剩余时间、状态、保存位置
2. **添加任务** —— 支持一次粘贴多条网址（每行一条）
3. **拖拽添加** —— 把浏览器里的链接直接拖进窗口
4. **暂停 / 继续 / 取消 / 删除** —— 暂停保留进度，可随时续传
5. **并发调度** —— 可调同时进行的任务数（1/2/3/5/8）
6. **限速** —— 单个任务可选限速档位
7. **系统托盘** —— 关闭窗口后后台继续下载，托盘显示总进度
8. **任务详情** —— 查看实时日志（重划记录、重试记录等）

![任务详情](docs/screenshot-detail.png)

### 命令行

```bash
pip install httpx

# 单个文件
python -m dman https://example.com/file.zip

# 指定连接数与输出位置
python -m dman https://example.com/file.zip -c 16 -d D:/downloads

# 限速 2MB/s
python -m dman https://example.com/file.zip --limit 2M

# 批量下载（每行一个 URL）
python -m dman -i urls.txt -d D:/downloads
```

## 命令行参数

| 参数 | 说明 | 默认值 |
|---|---|---|
| `url` | 下载地址 | — |
| `-i, --input-file` | 批量下载清单（每行一个 URL） | — |
| `-o, --output` | 指定输出文件名 | 服务器提供的文件名 |
| `-d, --output-dir` | 输出目录 | 当前目录 |
| `-c, --connections` | 并发连接数 | 8 |
| `-k, --chunks-per-conn` | 每连接初始分段数 | 3 |
| `--limit` | 全局限速，支持 K/M/G | 不限速 |
| `--referer` | Referer 请求头 | 无 |
| `--user-agent` | User-Agent 请求头 | 浏览器 UA |
| `--no-dynamic` | 禁用动态重划（固定分块，用于对比测试） | 开启重划 |
| `--no-proxy` | 忽略系统代理，直连 | 使用系统代理 |
| `--insecure` | 跳过 TLS 证书校验 | 校验 |
| `-q, --quiet` | 静默模式 | 否 |

## 核心原理

### 1. Range 探测
发 `Range: bytes=0-0` 请求。服务器返回 `206 Partial Content` 与
`Content-Range: bytes 0-0/104857600` 即可得知总大小，支持分段。

### 2. 偏移写入，天然免合并
目标文件先按总大小预分配。每条连接持有**独立文件句柄**，
写入前 seek 到自己区间的绝对偏移。各段自然就位，无需事后合并。

> Windows 关键点：必须加 `os.O_BINARY`，否则文本模式会把 `0x0a`
> 转成 `0x0d 0x0a`，导致文件膨胀且后续字节整体错位。

### 3. 动态区间重划（与固定分块的核心差异）
周期性测量各段的实测速率，把明显拖后腿的慢段的尾部区间切出来，
交给空闲且最快的连接接手。

判定基准是**各连接实测过的最高速率**（不是当前活跃段的速率）——
因为快连接往往已经把活干完退出，若只跟活跃段比就永远比不出快慢。

重划前做**收益核算**：抢区间节省的时间必须明显大于新增一次
HTTP 请求的开销，否则不重划。空闲连接数为 0 时也不重划
（切出来也无人下载，纯增开销）。

### 4. 断点续传
每 2 秒把各段进度写成 JSON 状态文件（临时文件 + 原子替换），
中断后重新运行自动从断点继续。

## 已知限制

1. **依赖 Range 支持**：服务器返回 `200`（忽略 Range）时退化为单连接下载。
2. **多连接不突破总带宽上限**：服务器端限速或单连接已跑满时，
   多开线程无收益，反而可能触发并发连接数限制。
3. **连接数存在最优值**：实测同一 CDN 在 16 连接时会出现部分连接被排队，
   反而比 4-8 连接更慢。默认 8 连接是稳妥选择。
4. **动态重划的收益依赖场景**：当同一服务器对不同连接分配不同带宽
   （P2P、CDN 节点差异）时收益明显；若所有连接同速则收益接近零。
   因此内置三重约束防止「重划得不偿失」（见下文）。
5. **不支持流媒体嗅探**：只处理标准 HTTP 直链。

## 实测性能

测试源：`https://file.drivergenius.com/dg_u11155498_197_4.exe`（106.1MB，支持 Range）

| 连接数 | 固定分块 | 动态重划 | 相对单连接 |
|---|---|---|---|
| 1 | 22.1s（4.8MB/s） | 22.1s | 1.00x |
| 2 | 11.8s | 11.3s | 1.96x |
| 4 | 10.9s | 10.9s | 2.03x |
| 8 | 10.9s | 11.3s | 2.03x |
| 16 | 14.5s（偶发 120s） | 11.1s（偶发 64s） | 不稳定 |

**结论：4-8 连接是该源的最优区间，速度约为单连接的 2 倍。**
16 连接时 CDN 开始排队，出现长尾抖动。

### 动态重划的三重约束

动态重划的代价是真实的：每次重划都要新建 HTTP 请求并握手。
早期版本在 106MB 文件上触发了 20+ 次重划，反而比固定分块慢 25%。

现版本用三重约束把开销控住：

1. **次数上限** —— 单次下载最多重划 8 次；
2. **收益门槛** —— 重划必须能节省至少 0.5 秒才动手；
3. **持续偏慢判定** —— 慢段必须连续 2 次测速都偏慢才动手，
   排除「刚起步速率尚未稳定」造成的误判。

实测重划次数从 20+ 降到 5 次，动态重划与固定分块持平，不再劣化。

## 项目结构

```
dman/
  core.py         下载内核：Range 探测、分段、动态重划、偏移写入、续传
  cli.py          命令行界面
  gui/
    app.py            GUI 入口（中文字体设置、测试钩子）
    mainwindow.py     主窗口、添加对话框、详情窗口、托盘
    manager.py        任务管理层：后台线程、并发调度、暂停/继续
dman_gui.py      GUI 启动入口（打包用）
build.spec       PyInstaller 打包配置
tools/
  make_testdata.py       生成测试样例文件（测试数据不入库）
  test_server.py         本地 Range 测试服务器
  limited_server.py      按连接分配带宽的测试服务器
  slow_region_server.py  按文件区间限速的测试服务器
  bench.py               公网速度对比
  bench_local.py         受控环境速度对比
  bench_dynamic.py       动态重划 vs 固定分块对比
  speed_bench.py         多连接速度基准
  test_resume2.py        续传验证
  gui_functional_test.py GUI 功能验证（15 项）
  gui_smoke_test.py      GUI 冒烟测试
  exe_e2e_test.py        打包产物端到端验证
  make_icon.py           生成应用图标
  window_shot.py         窗口截图（验证真实界面）
```

## 打包

```bash
pip install pyinstaller
python tools/make_icon.py
python -m PyInstaller build.spec --noconfirm
```

产物：`dist/dman.exe`（单文件，约 47MB，含 Python 运行时与 Qt 库，双击即用）。

## 测试

测试数据不入库，先按需生成：

```bash
python tools/make_testdata.py      # 生成 testdata/sample.bin (80MB) 与 small.bin (8MB)
```

```bash
# 启动本地测试服务器
python tools/test_server.py --root testdata --port 8877

# 完整性验证（各连接数下 MD5 必须与原文件一致）
python -m dman http://127.0.0.1:8877/sample.bin -d out -c 8
md5sum out/sample.bin testdata/sample.bin

# 续传验证
python tools/test_resume2.py

# GUI 功能验证（需先启动限速服务器）
python tools/limited_server.py --root testdata --port 8888 --mode per-conn --conn-kbps 2048
python tools/gui_functional_test.py

# 打包产物端到端验证
python tools/exe_e2e_test.py
```

## 贡献

欢迎参与改进，详见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 版本

0.2.0 —— 图形界面版（PySide6）+ 命令行版 + 打包产物

## 许可证

[MIT](LICENSE)
