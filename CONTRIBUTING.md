# 参与贡献

欢迎参与 dman 的改进，无论是报告问题、提交代码还是完善文档。

## 快速上手

```bash
git clone git@github.com:uzipi/dman.git
cd dman
python -m venv .venv
.venv/Scripts/activate        # Windows
pip install -r requirements.txt

# 生成测试数据
python tools/make_testdata.py
```

## 分支与提交

- 从 `main` 切出功能分支：`git checkout -b feature/xxx`
- 提交信息用中文或英文都可以，说清「改了什么、为什么」
- 一次提交只做一件事
- 合并前确保相关测试通过

## 提交前必须验证

下载器的核心是**字节级正确**，任何改动都必须通过完整性验证。

```bash
# 1. 启动测试服务器
python tools/test_server.py --root testdata --port 8877

# 2. 完整性：各连接数下 MD5 必须与原文件一致
python -m dman http://127.0.0.1:8877/sample.bin -d out -c 8
md5sum out/sample.bin testdata/sample.bin

# 3. 续传
python tools/test_resume2.py

# 4. 图形界面功能（需先启动限速服务器）
python tools/limited_server.py --root testdata --port 8888 --mode per-conn --conn-kbps 2048
python tools/gui_functional_test.py
```

涉及界面改动的，顺手跑一下截图核对：

```bash
python tools/gui_dialog_shot.py    # 生成 docs/ 下的界面截图
```

## 代码约定

- 中文注释，解释「为什么这么做」而非复述代码
- 下载内核（`dman/core.py`）与界面（`dman/gui/`）分离，界面层不碰网络逻辑
- 新增网络行为要考虑：重试策略、连接隔离、取消/暂停的响应

## 已知的技术要点

改动下载内核前请留意这几处，它们都是有实际原因的：

1. **Windows 下文件必须用 `O_BINARY` 打开** —— 文本模式会把 `0x0a` 转成 `0x0d 0x0a`，
   导致文件膨胀且后续字节整体错位。
2. **每线程独立文件句柄** —— 共用一个 fd 做 seek+write 会互相覆盖文件指针。
3. **每工作线程独立 HTTP 客户端** —— 共用 client 时，某条连接被服务器判坏会污染整个连接池。
4. **动态重划的三重约束** —— 次数上限、收益门槛、持续偏慢判定。
   去掉任何一条都会让重划得不偿失，反而比固定分块慢。
5. **重划基准用「各连接实测最高速率」** —— 不用当前活跃段的速率。
   快连接干完活就退出，只跟活跃段比永远比不出快慢。

## 报告问题

请附上：

- 系统版本、Python 版本
- 复现步骤
- 完整报错输出
- 如果涉及下载内容不一致，请附上 MD5 对比结果
