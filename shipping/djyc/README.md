# Walmart ERP MVP

本项目是一个本地运行的 Python 工具，用于把工厂内容表映射到 Walmart 上传模板，并对 `title`、`bullets`、`description` 三个内容字段生成 AI 候选结果。

## 核心约束

- 所有处理基于 `pandas.DataFrame`
- 原始内容保留在 `raw_*`
- 标准化内容保留在 `source_*`
- AI 候选结果写入 `ai_*`
- 最终人工确认结果写入 `final_*`
- 状态字段包含 `pending`、`generated`、`edited`、`approved`、`failed`
- 字段级错误写入 `title_error`、`bullets_error`、`description_error`
- 汇总错误写入 `error`
- 导出 Walmart 上传表时只使用 `final_*`

## 安装

```bash
pip install -r requirements.txt
```

## 运行方式

```bash
python -m walmart_tool.cli run ^
  --factory-file test-djyc.xlsx ^
  --template-file sample_walmart_template.xlsx ^
  --factory-sheet 产品信息 ^
  --template-sheet 0 ^
  --output-dir output ^
  --provider mock
```

```bash
python run_cli.py run ^
  --factory-file test-djyc.xlsx ^
  --template-file sample_walmart_template.xlsx ^
  --factory-sheet 产品信息 ^
  --template-sheet 0 ^
  --output-dir output ^
  --provider mock
```

兼容旧写法：

```bash
python -m walmart_tool.cli ^
  --factory-file test-djyc.xlsx ^
  --template-file sample_walmart_template.xlsx ^
  --factory-sheet 产品信息 ^
  --template-sheet 0 ^
  --output-dir output ^
  --provider mock
```

如果模板和审核表不是按行一一对应，可以传入：

```bash
--template-merge-key SKU --review-merge-key item_code
```

## 重生成示例

```bash
python run_cli.py regenerate ^
  --input output/review_output.xlsx ^
  --row-id 3 ^
  --field title ^
  --provider openai ^
  --output output/review_output.xlsx
```

## OpenAI Compatible 配置

```bash
set OPENAI_API_KEY=your_api_key
set OPENAI_BASE_URL=https://api.openai.com/v1
set OPENAI_MODEL=gpt-4o-mini
```

然后运行：

```bash
python run_cli.py run ^
  --factory-file test-djyc.xlsx ^
  --template-file sample_walmart_template.xlsx ^
  --factory-sheet 产品信息 ^
  --template-sheet 0 ^
  --output-dir output ^
  --provider openai
```

## 模块入口

- `walmart_tool.pipeline.SpreadsheetPipeline`
- `walmart_tool.ai.MockAiClient`
- `walmart_tool.ai.OpenAICompatibleClient`
- `walmart_tool.ai.get_ai_client`
