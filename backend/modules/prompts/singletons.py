"""Single editable prompts shared by all new book workflows."""
from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator
from backend.modules.contracts import MAX_PROMPT_LENGTH

DEFAULT_SINGLETONS = {
    "book_description": "用简洁自然的中文介绍这本书，160字以内。准确概括核心内容或人物处境，不编造情节，不写查证过程。",
    "video_title": "生成一条中文视频标题，格式为《书名》——核心观点或人生感悟。贴合本书，有思考和情感共鸣，避免夸张和虚构。参考：《蛤蟆先生去看心理医生》——真正的成长，不是变得更完美，而是变得更真实。只提供一条标题，不加编号或话题。",
}

class SingletonPromptUpdate(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_PROMPT_LENGTH)

    @field_validator("text", mode="before")
    @classmethod
    def trim_text(cls, value):
        return value.strip() if isinstance(value, str) else value

def list_singletons(db):
    with db() as conn:
        rows = conn.execute("SELECT kind,text FROM singleton_prompts ORDER BY kind").fetchall()
    return [dict(row) for row in rows]

def update_singleton(db, kind, value):
    if kind not in DEFAULT_SINGLETONS:
        raise HTTPException(400, "提示词类型无效")
    with db() as conn:
        conn.execute("UPDATE singleton_prompts SET text=? WHERE kind=?", (value.text, kind))
    return {"kind": kind, "text": value.text}
