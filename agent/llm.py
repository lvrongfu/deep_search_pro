from dotenv import load_dotenv,find_dotenv
import os
from langchain.chat_models import init_chat_model
key = os.getenv("close_api_key")
base_url = os.getenv("close_api_base_url")
# 加载配置文件
# find_dotenv() 确保找到 .env文件 递归查询当前项目文件夹
# load_dotenv(find_dotenv())

model = init_chat_model(
    model="deepseek-chat",
    temperature=0.9,
    # model="gpt-5.3-chat-latest",
    # model="gpt-5.5-pro-2026-04-23",
    # api_key=key,
    # base_url=base_url
    # model=os.getenv("LLM_QWEN_MAX"),
    # model_provider="openai"
)