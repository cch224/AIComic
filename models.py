"""
Pydantic 数据模型 — 请求体定义
"""
from pydantic import BaseModel


class GenerateRequest(BaseModel):
    """故事大纲生成请求"""
    keywords: str
    extra_instructions: str = ""


class StoryboardRequest(BaseModel):
    """分镜脚本生成请求"""
    text: str


class CharacterViewRequest(BaseModel):
    """人物三视图生成请求"""
    character_name: str
    character_role: str
    appearance: str
    personality: str = ""
    age: str = ""
    run_id: int = 0
