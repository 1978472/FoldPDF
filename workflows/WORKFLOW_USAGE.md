# 折角 PDF (FoldPDF) 自动化发布流水线使用说明

`workflows/release_workflow.py` 是基于 Antigravity `run-workflow` 引擎编写的标准化端到端交付流水线，将**代码审查 → 功能与双主题测试 → Conda 净室打包 → GitHub Release 发布**封装为一键可复用的自动化流程。

---

## 一、 流水线四个阶段与门禁机制

| 阶段 | 执行方式 | 核心内容 | 门禁规则 |
| :--- | :--- | :--- | :--- |
| **Phase 1: 并行代码审查与逻辑自检** | `parallel` 并发双 Agent | 同时派发「界面与交互审查员」与「底层引擎与打包兼容性审查员」，只读审查全部核心 `.py` / `.ps1` 模块 | 发现任意 **P0 阻断项** 立即中止，不进入测试与打包 |
| **Phase 2: 自动化功能测试与双主题截图验证** | `pipeline` 顺序双 Agent | 1. 跑光标保持、直拖磁吸、PDF 引擎、PDF⇄DOCX 双向转换回归测试<br>2. 离屏截取欢迎页/浅色/深色 3 张全图并用 `read_file` 目视防截断、防缩略图染蓝 | 任一检查项失败即中止 |
| **Phase 3: Conda 净室打包与独立启动验收** | 独立打包与验收 Agent | 注入 Conda `Library\bin` + `PySide6` + `shiboken6` 到 `PATH`，排除无关大包，打包纯英文命名的 `--onefile` `Portable.exe` 与纯 Python `Setup.exe`，随后在 `PATH=C:\Windows\System32;C:\Windows` 净室中独立启动 4–5 秒实测存活，并清理 `build/`、`dist/`、`*.spec` | 打包失败或净室闪退即中止发布 |
| **Phase 4: 更新文档、Git 推送与 GitHub Release 发布** | 发布 Agent（可跳过） | 更新 `README.md` 版本下载链接、校验 `.gitignore` 洁净度、提交并 `git push`、调用 `gh release create` 上传双成品并核验 `assets` 非空 | `skip_publish=True` 时自动跳过，仅保留本地验收成品 |

---

## 二、 通过 `run_workflow` 一键调用

### 1. 完整发布模式（审查 + 测试 + 打包 + 推送与 GitHub Release）

在对话中让 Agent 调用 `run_workflow` 工具：

```json
{
  "ScriptPath": "F:\\CDiskMoved\\UserFiles\\Desktop\\PDF文字编辑器\\折角PDF\\workflows\\release_workflow.py",
  "Description": "FoldPDF v2.0.2 端到端审查、净室打包与 GitHub Release 发布",
  "Args": {
    "version": "v2.0.2",
    "change_summary": "优化旋转页面选中框坐标映射，增强多行文字排版与深色主题细节",
    "skip_publish": false,
    "project_dir": "F:\\CDiskMoved\\UserFiles\\Desktop\\PDF文字编辑器\\折角PDF",
    "release_dir": "F:\\CDiskMoved\\UserFiles\\Desktop\\PDF文字编辑器\\折角PDF_发布安装包",
    "python_exe": "F:\\work\\python.exe",
    "repo": "1978472/FoldPDF"
  }
}
```

### 2. 本地试跑 / 仅打包验收模式（不推送不发 Release）

只需将 `skip_publish` 设为 `true`，其余未传参数将自动使用默认值：

```json
{
  "ScriptPath": "F:\\CDiskMoved\\UserFiles\\Desktop\\PDF文字编辑器\\折角PDF\\workflows\\release_workflow.py",
  "Description": "FoldPDF v2.0.2 本地审查测试与净室打包验证",
  "Args": {
    "version": "v2.0.2",
    "change_summary": "本地验证打包与净室启动",
    "skip_publish": true
  }
}
```

---

## 三、 `Args` 参数说明

| 参数名 | 类型 | 是否必填 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `version` | `string` | 推荐填写 | `"v2.0.2"` | 发布版本号（自动规范为小写 `v` 前缀，如 `v2.0.2`），同时用于 Git Tag 与纯英文安装包文件名 |
| `change_summary` | `string` | 可选 | `"常规体验优化与稳定性修复"` | 本次版本变更摘要，会注入审查上下文、Git 提交信息与 GitHub Release 说明 |
| `skip_publish` | `boolean` | 可选 | `false` | 设为 `true` 时跳过 Phase 4（不改 `README.md`、不执行 `git push` 与 `gh release create`） |
| `project_dir` | `string` | 可选 | `F:\CDiskMoved\UserFiles\Desktop\PDF文字编辑器\折角PDF` | 折角 PDF 源码仓库根目录 |
| `release_dir` | `string` | 可选 | `<project_dir 上级>\折角PDF_发布安装包` | 最终 `Setup.exe` 与 `Portable.exe` 的输出目录 |
| `python_exe` | `string` | 可选 | `F:\work\python.exe` | 用于测试与打包的 Conda Python 解释器绝对路径（流水线自动推导其 `Library\bin` 与 `site-packages` DLL 路径） |
| `repo` | `string` | 可选 | `"1978472/FoldPDF"` | 目标 GitHub 仓库（`owner/repo` 格式），供 `gh release` 使用 |

---

## 四、 产出物命名规范与前置依赖

- **成品命名（纯英文，避免 GitHub Release 剥离中文）**：
  - 安装向导：`FoldPDF_<version>_Setup.exe`
  - 绿色单文件便携版：`FoldPDF_<version>_Portable.exe`
- **环境要求**：
  - 系统 `PATH` 可用 Python 3.8+（供 `run_workflow` 执行编排脚本）；
  - `python_exe` 所在 Conda 环境已安装 `PySide6`、`PyMuPDF`、`Pillow`、`fonttools`、`pywin32`、`pyinstaller`；
  - 执行完整发布（`skip_publish: false`）时，本机 `git` 与 `gh` CLI 需已完成 GitHub 登录鉴权。
