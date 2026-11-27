"""折角 PDF (FoldPDF) 端到端自动化交付流水线（run-workflow 脚本）。

四阶段编排：
  Phase 1: 并行代码审查与逻辑自检（UI 审查 + 引擎与打包兼容性审查）
  Phase 2: 自动化功能测试与双主题截图验证（功能回归 + 离屏三图目视核对）
  Phase 3: Conda 净室打包与独立启动验收（DLL PATH 注入 + 瘦身排除 + 净室存活）
  Phase 4: 更新文档、Git 推送与 GitHub Release 发布（支持 skip_publish 跳过）

通过 `run_workflow(ScriptPath=..., Args={...}, Description=...)` 调用。
"""

import json
from pathlib import Path

# ---------------------------------------------------------------------------
# 1. 解析并校验流水线输入参数 (args)
# ---------------------------------------------------------------------------
_raw_args = args if isinstance(args, dict) else {}

raw_version = str(_raw_args.get("version", "v2.0.2")).strip()
if not raw_version:
    raise ValueError("参数 `version` 不能为空，例如 'v2.0.2'。")
version = raw_version if raw_version.startswith(("v", "V")) else f"v{raw_version}"
version = f"v{version[1:]}"  # 统一小写 v 前缀，保证 Tag 与文件名一致

change_summary = str(_raw_args.get("change_summary", "")).strip() or "常规体验优化与稳定性修复"
skip_review = bool(_raw_args.get("skip_review", False))
skip_publish = bool(_raw_args.get("skip_publish", False))
project_dir = str(
    _raw_args.get("project_dir", r"F:\CDiskMoved\UserFiles\Desktop\PDF文字编辑器\折角PDF")
).strip()
release_dir = str(
    _raw_args.get("release_dir", str(Path(project_dir).parent / "折角PDF_发布安装包"))
).strip()
python_exe = str(_raw_args.get("python_exe", r"F:\work\python.exe")).strip()
repo = str(_raw_args.get("repo", "1978472/FoldPDF")).strip()

conda_root = str(Path(python_exe).resolve().parent)
setup_filename = f"FoldPDF_{version}_Setup.exe"
portable_filename = f"FoldPDF_{version}_Portable.exe"
setup_exe_path = str(Path(release_dir) / setup_filename)
portable_exe_path = str(Path(release_dir) / portable_filename)

# PyInstaller 必须排除的无关科学计算与冲突框架大包
EXCLUDED_MODULES = [
    "numpy",
    "pandas",
    "scipy",
    "matplotlib",
    "dask",
    "IPython",
    "jupyter",
    "pytest",
    "tkinter",
    "torch",
    "astroid",
    "numba",
    "PyQt6",
    "PyQt5",
    "setuptools",
]
EXCLUDE_FLAGS = " ".join(f"--exclude-module {m}" for m in EXCLUDED_MODULES)

# Conda 打包前必须注入 PATH 的 DLL 目录
CONDA_DLL_DIRS = [
    str(Path(conda_root) / "Library" / "bin"),
    str(Path(conda_root) / "Lib" / "site-packages" / "PySide6"),
    str(Path(conda_root) / "Lib" / "site-packages" / "shiboken6"),
]

log(
    f"启动 FoldPDF 发布流水线 | 版本={version} | 仓库={repo} | "
    f"跳过发布={skip_publish} | 项目目录={project_dir}"
)

# ---------------------------------------------------------------------------
# 2. 公共 JSON Schema 定义
# ---------------------------------------------------------------------------
REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "scope": {"type": "string"},
        "passed": {"type": "boolean"},
        "p0_blockers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": "string"},
                    "location": {"type": "string"},
                    "issue": {"type": "string"},
                    "fix_suggestion": {"type": "string"},
                },
                "required": ["file", "location", "issue", "fix_suggestion"],
            },
        },
        "p1_warnings": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": ["scope", "passed", "p0_blockers", "p1_warnings", "summary"],
}

TEST_STAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "stage": {"type": "string"},
        "passed": {"type": "boolean"},
        "checks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "passed": {"type": "boolean"},
                    "detail": {"type": "string"},
                },
                "required": ["name", "passed", "detail"],
            },
        },
        "screenshot_paths": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": ["stage", "passed", "checks", "screenshot_paths", "summary"],
}

PACKAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "passed": {"type": "boolean"},
        "setup_exe": {"type": "string"},
        "portable_exe": {"type": "string"},
        "setup_size_mb": {"type": "number"},
        "portable_size_mb": {"type": "number"},
        "clean_room_passed": {"type": "boolean"},
        "clean_room_detail": {"type": "string"},
        "cleaned_temp_dirs": {"type": "boolean"},
        "summary": {"type": "string"},
    },
    "required": [
        "passed",
        "setup_exe",
        "portable_exe",
        "setup_size_mb",
        "portable_size_mb",
        "clean_room_passed",
        "clean_room_detail",
        "cleaned_temp_dirs",
        "summary",
    ],
}

PUBLISH_SCHEMA = {
    "type": "object",
    "properties": {
        "published": {"type": "boolean"},
        "release_url": {"type": "string"},
        "commit_sha": {"type": "string"},
        "assets": {"type": "array", "items": {"type": "string"}},
        "readme_updated": {"type": "boolean"},
        "summary": {"type": "string"},
    },
    "required": [
        "published",
        "release_url",
        "commit_sha",
        "assets",
        "readme_updated",
        "summary",
    ],
}

# ===========================================================================
# Phase 1: 并行代码审查与逻辑自检
# ===========================================================================
phase("Phase 1: 并行代码审查与逻辑自检")

review_targets = [
    {
        "role": "界面与交互审查员",
        "scope": "UI 与交互层",
        "files": [
            "main_window.py",
            "canvas_view.py",
            "inspector_panel.py",
            "thumbnail_panel.py",
            "dialogs.py",
            "theme.py",
        ],
        "focus": (
            "1. 检查编辑文字时光标位置保持、直拖定位与磁吸对齐逻辑是否完整无回归；\n"
            "2. 检查高分屏 PassThrough 缩放、浅色/深色双主题切换、工具栏短标签防 `...` 截断、"
            "缩略图 QIcon Normal/Selected 绑定防染蓝；\n"
            "3. 检查撤销/重做状态同步、快捷键焦点冲突、旋转页面选中框坐标映射及空文档边界崩溃。"
        ),
    },
    {
        "role": "底层引擎与打包兼容性审查员",
        "scope": "核心引擎与冻结打包层",
        "files": [
            "pdf_engine.py",
            "font_match.py",
            "workers.py",
            "windows_ocr.ps1",
            "pdf_text_editor.py",
        ],
        "focus": (
            "1. 检查 PyInstaller 冻结运行兼容性：只读资源统一通过 `Path(getattr(sys, '_MEIPASS', APP_DIR))` 读取，"
            "可写数据（settings.json、临时文件）统一写入 `%LOCALAPPDATA%\\FoldPDF`，非冻结时才将 `vendor/` 加入 `sys.path`；\n"
            "2. 检查耗时任务（OCR、格式转换）均在 `QThread` 中执行且跨线程独立打开 PDF 文件路径，不共用 `fitz.Document`；\n"
            "3. 检查 `PDF → DOCX` 纯 Python OOXML 方案与 `DOCX → PDF` Word COM（`CreateBookmarks=1` + `finally` 清理进程）、"
            "扫描件底色采样与旋转页面坐标映射无严重隐患。"
        ),
    },
]


def _make_review_agent(target: dict):
    files_list = "、".join(target["files"])
    prompt = (
        f"你是折角 PDF (FoldPDF) 的{target['role']}。本次发布版本为 `{version}`，"
        f"变更摘要：{change_summary}。\n"
        f"请对目录 `{project_dir}` 下的以下文件执行【只读深度审查】（严禁修改任何文件）：\n"
        f"{files_list}\n\n"
        f"重点审查项：\n{target['focus']}\n\n"
        "判定标准：\n"
        "- 仅将必然导致崩溃、数据损坏、打包后无法启动、核心功能失效的问题列为 `p0_blockers`；\n"
        "- 若 `p0_blockers` 为空则 `passed` 为 `true`，否则为 `false`；\n"
        "- 非阻断优化建议记入 `p1_warnings`。\n"
        "完成后调用 finish 返回严格符合 schema 的中文 JSON。"
    )
    return agent(prompt, schema=REVIEW_SCHEMA, role=target["role"])


if skip_review:
    log("已按参数跳过 Phase 1 并行审查，直接进入 Phase 2。")
else:
    review_results = await parallel(review_targets, _make_review_agent)

    all_blockers = []
    for res in review_results:
        log(
            f"[审查完成] {res['scope']} | passed={res['passed']} | "
            f"P0={len(res['p0_blockers'])} | P1={len(res['p1_warnings'])} | {res['summary']}"
        )
        for b in res["p0_blockers"]:
            all_blockers.append(
                f"[{res['scope']}] {b['file']} ({b['location']}): {b['issue']} -> 建议: {b['fix_suggestion']}"
            )

    if all_blockers or any(not r["passed"] for r in review_results):
        blocker_text = "\n".join(f"  - {item}" for item in all_blockers) or "  - 审查未通过（无明细）"
        log(f"Phase 1 发现阻断项，终止后续测试与打包：\n{blocker_text}")
        raise RuntimeError(f"Phase 1 代码审查发现 P0 阻断项，已中止发布：\n{blocker_text}")

# ===========================================================================
# Phase 2: 自动化功能测试与双主题截图验证
# ===========================================================================
phase("Phase 2: 自动化功能测试与双主题截图验证")

verification_stages = [
    {
        "role": "自动化功能回归测试员",
        "stage": "功能与双向转换回归测试",
        "prompt": (
            f"你是折角 PDF (FoldPDF) 自动化测试验证员。请使用 `{python_exe}` 在项目目录 `{project_dir}` "
            "编写临时测试脚本（放到系统临时目录或 scratch 目录，严禁污染仓库源码）并执行以下端到端回归测试：\n"
            "1. 光标位置保持测试：模拟在右侧属性面板连续编辑多行文字，验证光标不会跳回文本最前面；\n"
            "2. 添加文字直拖与磁吸对齐测试：验证新增文字支持画布直接拖拽定位及参考线磁吸对齐逻辑；\n"
            "3. PDF 引擎核心测试：生成真实测试 PDF，验证改字、保留旋转角度、底色采样、涂抹遮挡、撤销/重做与页面旋转/重排；\n"
            "4. 双向格式转换测试：验证纯 Python OOXML `PDF → DOCX` 生成有效可解析的 `.docx`，"
            "并在本机安装 Word 时验证 `DOCX → PDF` 无残留 `WINWORD.EXE` 进程。\n"
            "所有测试运行完毕后清理临时产物，通过 finish 返回严格符合 schema 的中文 JSON（`screenshot_paths` 可为空数组）。"
        ),
    },
    {
        "role": "双主题与欢迎页视觉验收员",
        "stage": "双主题离屏截图目视核对",
        "prompt": (
            f"你是折角 PDF (FoldPDF) 界面视觉验收员。请使用 `{python_exe}` 在项目目录 `{project_dir}` "
            "离屏（如 `QT_QPA_PLATFORM=offscreen` 或隐藏窗口抓取）加载一份真实样例 PDF，截取以下 3 张完整窗口截图"
            "（保存到临时目录，切勿提前覆盖仓库中未确认的文件）：\n"
            "1. 欢迎页（welcome.png）\n"
            "2. 浅色办公主题主界面（light_mode.png）\n"
            "3. 护眼深色主题主界面（dark_mode.png）\n\n"
            "截图完成后，必须调用 `read_file` 亲自目视检查 3 张 PNG，逐项核验：\n"
            "- 顶部工具栏按钮无文字截断或 `...` 省略号；\n"
            "- 左侧缩略图选中页无系统默认染蓝异常；\n"
            "- 浅色与深色主题文字对比度清晰、无白字白底/黑字黑底或控件重叠错位。\n"
            "通过 finish 返回严格符合 schema 的中文 JSON，并在 `screenshot_paths` 中填入 3 张截图的绝对路径。"
        ),
    },
]

test_results = await pipeline(
    verification_stages,
    lambda s: agent(s["prompt"], schema=TEST_STAGE_SCHEMA, role=s["role"]),
)

verified_screenshots = []
for res in test_results:
    failed_checks = [c for c in res["checks"] if not c["passed"]]
    log(
        f"[测试阶段] {res['stage']} | passed={res['passed']} | "
        f"通过 {len(res['checks']) - len(failed_checks)}/{len(res['checks'])} | {res['summary']}"
    )
    verified_screenshots.extend(res.get("screenshot_paths", []))
    if not res["passed"] or failed_checks:
        detail = "; ".join(f"{c['name']}: {c['detail']}" for c in failed_checks) or res["summary"]
        raise RuntimeError(f"Phase 2 `{res['stage']}` 验收失败：{detail}")

# ===========================================================================
# Phase 3: Conda 净室打包与独立启动验收
# ===========================================================================
phase("Phase 3: Conda 净室打包与独立启动验收")

dll_dirs_text = "\n".join(f"  - `{d}`" for d in CONDA_DLL_DIRS)

package_prompt = (
    f"你是折角 PDF (FoldPDF) Windows 桌面打包与净室验收工程师。\n"
    f"- 项目目录：`{project_dir}`\n"
    f"- 输出目录：`{release_dir}`（若不存在则创建）\n"
    f"- Python 解释器：`{python_exe}`（Conda 根目录：`{conda_root}`）\n"
    f"- 目标版本：`{version}`\n"
    f"- 目标纯英文成品文件名（严禁含中文，防止 GitHub Release 自动剥离中文字符）：\n"
    f"  1. 绿色单文件便携版：`{portable_exe_path}`\n"
    f"  2. 单文件一键安装向导：`{setup_exe_path}`\n\n"
    "请严格遵守以下 Windows 桌面打包铁律执行打包与验收：\n"
    "1. **Conda DLL PATH 注入（必须先于 PyInstaller 执行）**：\n"
    f"   在运行 PyInstaller 的同一命令环境前，将以下目录全部前置注入 `PATH`：\n{dll_dirs_text}\n"
    "   确保 `Qt6*.dll`、`ffi.dll`、`libmpdec-4.dll`、`libcrypto`、`libssl` 等底层库完整打入。\n"
    "2. **PyInstaller 瘦身打包 `--onefile` 绿色便携版**：\n"
    "   - 入口为 `pdf_text_editor.py`，使用 `--noconsole --onefile --clean`；\n"
    "   - 指定应用图标 `--icon foldpdf.ico`，并通过 `--add-data` 打包只读资源 "
    "`foldpdf.ico`、`foldpdf_icon.png`、`windows_ocr.ps1`；\n"
    f"   - 必须附带排除参数：`{EXCLUDE_FLAGS}`；\n"
    f"   - 产物输出并重命名为 `{portable_exe_path}`。\n"
    "3. **纯 Python 单文件一键安装向导 `Setup.exe`（严禁使用 `iexpress.exe`）**：\n"
    "   - 将 `Portable.exe`（或压缩后的 `Portable.zip`）内嵌进纯 Python 标准库安装引导脚本，并用 PyInstaller `--onefile --noconsole` "
    f"打包为 `{setup_exe_path}`（同样附带图标与精简 `--exclude-module`）；\n"
    "   - 安装向导需通过 Win32 API `SHGetFolderPathW(0, 0x0010, ...)` 自动兼容被重定向到其他盘的真实桌面路径，"
    "解压/安装至 `%LOCALAPPDATA%\\FoldPDF\\App`，创建桌面与开始菜单快捷方式，并生成一键卸载脚本 `卸载折角PDF.bat`。\n"
    "4. **净室隔离独立启动验收（发布前必过门禁）**：\n"
    "   - 将子进程环境变量 `PATH` 临时清空并仅设为 `C:\\Windows\\System32;C:\\Windows`（彻底屏蔽本机 Python/Conda）；\n"
    f"   - 将 `{portable_exe_path}` 复制到一个全新独立的空临时目录中启动；\n"
    "   - 观察进程至少存活 4–5 秒且无闪退、无 `Failed to load Python DLL` / `LoadLibrary` 报错，随后正常结束测试进程并删除临时副本。\n"
    "5. **仓库洁净清理**：\n"
    f"   - 清理 `{project_dir}` 下产生的临时 `build/`、`dist/` 及 `*.spec` 文件（保留 `{release_dir}` 中的双成品）。\n\n"
    "完成后调用 finish 返回严格符合 schema 的中文 JSON。"
)

pkg_result = await agent(
    package_prompt,
    schema=PACKAGE_SCHEMA,
    role="Conda 净室打包与验收员",
)

log(
    f"[打包完成] passed={pkg_result['passed']} | clean_room={pkg_result['clean_room_passed']} | "
    f"Setup={pkg_result['setup_size_mb']:.1f}MB | Portable={pkg_result['portable_size_mb']:.1f}MB | "
    f"{pkg_result['summary']}"
)

if not pkg_result["passed"] or not pkg_result["clean_room_passed"]:
    raise RuntimeError(
        f"Phase 3 打包或净室启动验收未通过：{pkg_result['clean_room_detail']} | {pkg_result['summary']}"
    )

# ===========================================================================
# Phase 4: 更新文档、Git 推送与 GitHub Release 发布
# ===========================================================================
phase("Phase 4: 更新文档、Git 推送与 GitHub Release 发布")

if skip_publish:
    log("参数 `skip_publish=True`，已跳过文档提交、Git 推送与 GitHub Release 发布。")
    publish_result = {
        "published": False,
        "release_url": "",
        "commit_sha": "",
        "assets": [pkg_result["setup_exe"], pkg_result["portable_exe"]],
        "readme_updated": False,
        "summary": "已按 skip_publish=True 跳过远程发布，仅保留本地验收成品。",
    }
else:
    screenshots_hint = (
        "、".join(verified_screenshots)
        if verified_screenshots
        else "（若 Phase 2 未更新截图则保持现有 docs/ 截图不变）"
    )
    publish_prompt = (
        f"你是折角 PDF (FoldPDF) 文档维护与 GitHub Release 发布员。\n"
        f"- 项目目录：`{project_dir}`\n"
        f"- 目标仓库：`{repo}`\n"
        f"- 发布版本：`{version}`\n"
        f"- 变更摘要：{change_summary}\n"
        f"- 已通过净室验收的双成品：\n"
        f"  - 安装向导：`{pkg_result['setup_exe']}`（{pkg_result['setup_size_mb']:.1f} MB）\n"
        f"  - 绿色便携版：`{pkg_result['portable_exe']}`（{pkg_result['portable_size_mb']:.1f} MB）\n"
        f"- Phase 2 核验截图：{screenshots_hint}\n\n"
        "请按以下步骤完成开源交付：\n"
        f"1. **更新 `README.md`**：将下载与安装章节的文件名更新为 `{setup_filename}` 与 `{portable_filename}`，"
        "保持原有居中 Logo、徽章、截图、核心特性表与快捷键速查表结构完整；如有需要可同步刷新 `docs/` 截图。\n"
        "2. **仓库洁净度核查与提交推送**：\n"
        "   - 确认 `.gitignore` 已排除 `vendor/`、`build/`、`dist/`、`*.spec`、`*.lnk`、`*.cmd`、`settings.json` 等；\n"
        f"   - 执行 `git status`，仅暂存合法源码与文档变更，提交（提交信息包含 `{version}` 与变更摘要）并 `git push` 到远端。\n"
        "3. **GitHub Release 发布与资产核验**：\n"
        f"   - 执行 `gh release create {version} \"{pkg_result['setup_exe']}\" \"{pkg_result['portable_exe']}\" "
        f"--repo {repo} --title \"折角 PDF (FoldPDF) {version}\" --notes \"...\"`（发布说明用简体中文清晰列出本次更新与两款成品说明）；\n"
        f"   - 随后执行 `gh release view {version} --repo {repo} --json url,assets`，确认返回非空且包含纯英文资产 "
        f"`{setup_filename}` 与 `{portable_filename}`。\n\n"
        "完成后调用 finish 返回严格符合 schema 的中文 JSON。"
    )
    publish_result = await agent(
        publish_prompt,
        schema=PUBLISH_SCHEMA,
        role="文档与 GitHub Release 发布员",
    )
    log(
        f"[发布完成] published={publish_result['published']} | "
        f"url={publish_result['release_url']} | assets={publish_result['assets']}"
    )
    if not publish_result["published"] or len(publish_result["assets"]) < 2:
        raise RuntimeError(f"Phase 4 GitHub Release 发布或资产核验失败：{publish_result['summary']}")

# ---------------------------------------------------------------------------
# 3. 汇总输出
# ---------------------------------------------------------------------------
final_report = {
    "version": version,
    "repo": repo,
    "skip_publish": skip_publish,
    "phase1_review": [
        {"scope": r["scope"], "passed": r["passed"], "p1_count": len(r["p1_warnings"])}
        for r in review_results
    ],
    "phase2_tests": [
        {"stage": r["stage"], "passed": r["passed"], "check_count": len(r["checks"])}
        for r in test_results
    ],
    "phase3_package": {
        "setup_exe": pkg_result["setup_exe"],
        "portable_exe": pkg_result["portable_exe"],
        "setup_size_mb": pkg_result["setup_size_mb"],
        "portable_size_mb": pkg_result["portable_size_mb"],
        "clean_room_passed": pkg_result["clean_room_passed"],
    },
    "phase4_publish": publish_result,
}

log(f"FoldPDF {version} 端到端流水线全部完成。")
print(json.dumps(final_report, ensure_ascii=False, indent=2))
