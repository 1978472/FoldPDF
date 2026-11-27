<div align="center">

<img src="docs/icon.png" width="112" height="112" alt="折角 PDF Logo" />

# 折角 PDF (FoldPDF)

**一款轻量、高颜值、所见即所得的 Windows 本地 PDF 文字编辑器**

[![Release](https://img.shields.io/github/v/release/1978472/FoldPDF?style=flat-square&color=E5484D)](https://github.com/1978472/FoldPDF/releases)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-blue?style=flat-square)](https://github.com/1978472/FoldPDF)
[![Python](https://img.shields.io/badge/Python-3.11%2B%20%7C%20PySide6-3776AB?style=flat-square)](https://github.com/1978472/FoldPDF)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)

[📥 下载安装包 (Releases)](https://github.com/1978472/FoldPDF/releases/latest) · [✨ 核心特性](#-核心特性) · [🖼️ 界面预览](#️-界面预览) · [⌨️ 快捷键](#️-常用快捷键)

</div>

---

## 📖 项目简介

**折角 PDF (FoldPDF)** 专为日常改字、工程图纸标注修改、扫描件 OCR 编辑与格式转换而设计。全部处理**纯本地离线完成**，不上传任何文档到云端，打开即用、干净无广告。

基于 **PySide6 + PyMuPDF** 构建，内置极简浅色与护眼深色双主题，搭配高分屏锐利渲染与“点击即改、所见即所得”的现代三栏交互体验。

---

## 🖼️ 界面预览

### 1. 浅色办公主题（三栏实时编辑）
> 左侧页面缩略图与书签导航，中间高分屏交互画布，右侧实时修改文字内容（支持换行）、字体、字号、颜色、字距与位置偏移。

![浅色办公主题界面](docs/light_mode.png)

### 2. 护眼深色主题
> 右上角一键切换深色模式，并自动记忆用户偏好。

![护眼深色主题界面](docs/dark_mode.png)

### 3. 极简欢迎页与拖放打开
> 支持直接将 `.pdf` 或 `.docx/.doc` 文件拖拽进窗口，自动记录最近打开历史。

![欢迎页界面](docs/welcome.png)

---

## ✨ 核心特性

| 模块 | 功能亮点 |
| :--- | :--- |
| **所见即所得改字** | 鼠标悬停自动亮框，单击文字在右侧实时改字、换字体（常用中英文字体置顶）、改颜色、调字号/字距、支持多行换行，支持画布直拖位置与方向键微调 |
| **工程标注保角修改** | 专为 CAD/工程图纸 PDF 优化，修改数字或公差时自动保留原文字旋转角度、颜色与尺寸线/箭头 |
| **异步 OCR + 智能底色** | 调用 Windows 本地 OCR 引擎后台异步识别（支持单页或一键全文档），不卡顿界面；扫描件改字自动采样周围纸张底色填充，告别突兀白块 |
| **自由贴图与涂抹遮挡** | 支持替换已有图片、拖框自由插入图片/透明电子签名，以及“涂抹遮挡”工具一键按周围底色抹除旧印章或杂点 |
| **页面管理** | 左侧缩略图右键支持顺/逆时针旋转 90°、上移/下移调序、删除页面、合并其他 PDF、单独拆分导出指定页 |
| **PDF ⇄ Word 双向转换** | 内置零依赖高保真 `PDF → DOCX` 转换，以及调用本机 Microsoft Word 引擎的 `DOCX → PDF`（保留目录书签） |
| **快捷导出与对比** | 一键导出当前页或全部页为高清 PNG/JPG（150/200/300 DPI）、提取/复制整页纯文本，支持一键对比原稿与多步撤销/重做 |

---

## 📥 下载与安装

### 方式一：普通用户（推荐，免安装 Python）
前往 [GitHub Releases](https://github.com/1978472/FoldPDF/releases/latest) 下载：
- **`FoldPDF_v2.0.2_Setup.exe`**：双击一键安装向导，自动配置桌面与开始菜单快捷方式（附带一键卸载脚本）。
- **`FoldPDF_v2.0.2_Portable.exe`**：绿色单文件便携版，无需解压、无需附属文件夹，拖到任何位置双击即可运行。

### 方式二：开发者源码运行
```bash
git clone https://github.com/1978472/FoldPDF.git
cd FoldPDF
pip install -r requirements.txt
python pdf_text_editor.py
```

---

## ⌨️ 常用快捷键

| 快捷键 | 功能 |
| :--- | :--- |
| `Ctrl + O` | 打开 PDF 文件 |
| `Ctrl + S` / `Ctrl + Shift + S` | 另存为 PDF 副本（保护原文件不被覆盖） |
| `Ctrl + Z` / `Ctrl + Y` | 撤销 / 重做 |
| `Ctrl + F` | 全局查找与批量替换 |
| `Ctrl + 鼠标滚轮` | 缩放页面 |
| `空格 + 鼠标左键` 或 `鼠标中键` | 拖动画布平移 |
| `PageUp` / `PageDown` | 上一页 / 下一页 |
| `方向键` / `Shift + 方向键` | 微调选中文字位置（1 pt / 5 pt） |
| `Delete` | 一键删除选中文字 |
| `Esc` | 退出当前工具或取消选择 |

---

## 📄 开源协议

本项目基于 [MIT License](LICENSE) 开源。
