"""
配置加载模块
- 从 config.yaml 读取配置
- 支持环境变量覆盖 API 密钥（优先级：环境变量 > config.yaml）
"""
import os
import yaml
from pathlib import Path

CONFIG_PATH = Path(__file__).parent / "config.yaml"


def load_config() -> dict:
    """加载配置，支持环境变量覆盖敏感字段"""
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    # 环境变量覆盖映射
    env_map = {
        "DEEPSEEK_API_KEY": ["ai_outline", "ai_story", "ai_storyboard"],
        "OPENAI_API_KEY": ["gpt_image"],
        "AI_OUTLINE_KEY": ["ai_outline"],
        "AI_STORY_KEY": ["ai_story"],
        "AI_STORYBOARD_KEY": ["ai_storyboard"],
        "GPT_IMAGE_KEY": ["gpt_image"],
    }

    for env_key, sections in env_map.items():
        val = os.environ.get(env_key)
        if val:
            for section in sections:
                if section in cfg and isinstance(cfg[section], dict):
                    cfg[section]["api_key"] = val

    return cfg


def normalize_api_base(url: str) -> str:
    """确保 API Base URL 以 /v1 结尾"""
    url = url.rstrip("/")
    if not url.endswith("/v1"):
        url += "/v1"
    return url
