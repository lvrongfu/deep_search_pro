#  get_assistant_list 获取聊天助手和知识库信息
#  create_ask_delete  创建提问和删除会话获取rag查询结果
import traceback
import requests
from langchain_core.tools import tool
# 导入依赖
from ragflow_sdk import RAGFlow  # 链接rag服务的客户端
from ragflow_sdk.modules.chat import Chat  # 用于构造 Chat 对象

from api.monitor import monitor
from rawflow.rag_config import _load_ragflow_env

# 创建一个ragflow的客户端
api_key , base_url =_load_ragflow_env()
ragflow_client = RAGFlow(api_key=api_key,base_url=base_url)


def _fetch_chats_from_api(api_key: str, base_url: str, name: str = None) -> list[dict]:
    """
    直接调用 RAGFlow API 获取聊天助手列表。
    绕过 ragflow_sdk 0.24.0 的解析 bug（SDK 未处理 data 为 dict 的分页格式）。
    返回聊天字典的列表。
    """
    params = {"page": 1, "page_size": 30}
    if name:
        params["name"] = name

    resp = requests.get(
        f"{base_url}/api/v1/chats",
        headers={"Authorization": f"Bearer {api_key}"},
        params=params,
        timeout=30,
    )
    data = resp.json()
    if data.get("code") != 0:
        raise Exception(f"RAGFlow API 返回错误: {data.get('message', 'unknown error')}")

    raw_data = data["data"]
    # 兼容新旧两种 API 格式:
    #   旧格式: data 直接是列表 [{...}, {...}]
    #   新格式: data 是分页对象 {"chats": [{...}, {...}], "total": N}
    if isinstance(raw_data, dict):
        return raw_data.get("chats", [])
    elif isinstance(raw_data, list):
        return raw_data
    else:
        return []


# 1. 查询现在知识库中有哪些聊天助手和对应知识库的信息 （方便我们知道rag可以给我们提供哪些数据）
@tool
def get_assistant_list() -> str:
    """
    调用此工具，可以查询ragflow服务器中有哪些助手和助手关联的知识库信息！
    供模型参考，可以从哪个助手获取对应的内部文档信息！
    强调：想向某个助手提问，必须想要调用此工具查询助手的信息和名称
    返回结果： 有-> 名称:助手名称,助手描述：xxxx,关联的知识库：知识库的名、知识库的名字、
             没有 -> 没有任何可用助手
             异常 -> 查询助手信息异常，无可用助手
    :return:
    """

    # 埋点,调用工具了告诉前端哪个工具被调用了！！
    monitor.report_tool(tool_name="ragflow聊天助手列表查询工具：get_assistant_list")

    try:
        # 直接调用 API（绕过 ragflow_sdk 的 list_chats 解析 bug）
        chat_list = _fetch_chats_from_api(api_key, base_url)
        if not chat_list:
            return "没有任何可用助手"

        count_chat_info = ""  # 存储所有会话信息
        for chat in chat_list:
            # kb_names: 新格式 RAGFlow 已解析的知识库名列表
            # dataset_ids: 新格式数据集 ID 列表（fallback）
            kb_names = chat.get("kb_names") or chat.get("dataset_ids") or []
            if isinstance(kb_names, list):
                kb_names_str = '、'.join(str(n) for n in kb_names)
            else:
                kb_names_str = str(kb_names)

            # 拼接当前助手的信息 + 知识库信息
            count_chat_info += (
                f"助手名称:{chat.get('name', 'unknown')};"
                f"功能介绍：{chat.get('description', '')};"
                f" 关联的知识库：{kb_names_str} \n"
            )
        return count_chat_info
    except Exception as e:
        tb = traceback.format_exc()
        print(f"[ERROR] get_assistant_list 异常详情:\n{tb}")
        return f"查询助手信息异常，无可用助手,异常信息:{str(e)}"

# 2. 对某个助手进行提问（创建会话 -》 提问 -》 删除会话）
@tool
def create_ask_delete(chat_name,question)->str:
    """
    想某个助手，创建单次会话进行提问，提问完毕以后会关闭会话！
    主要查询ragflow中相关的信息！
    注意：调用此工具之前，必须先调用 get_assistant_list工具明确查询助手的名字和对应的问题
    :param chat_name: 助手的名字！上一个工具get_assistant_list告诉大模型的只有名字
    :param question: 本次提问的问题
    :return: 返回提问的结果
    """
    # 埋点,调用工具了告诉前端哪个工具被调用了！！
    monitor.report_tool(tool_name="ragflow提问助手工具：create_ask_delete",args={"chat_name":chat_name,"question":question})
    # 1. 创建ragflow客户端
    # 2. 查询对应name的chat
    try:
        # 直接调用 API 查找助手（绕过 ragflow_sdk 的 list_chats 解析 bug）
        chats = _fetch_chats_from_api(api_key, base_url, name=chat_name)
        if not chats:
            return f"未找到名为 '{chat_name}' 的助手，请先调用 get_assistant_list 确认助手名称"
        chat_data = chats[0]
        # 用 API 返回的数据手动构造 Chat 对象（避免 SDK 解析 dict 格式 data 时崩溃）
        use_chat = Chat(ragflow_client, {"id": chat_data["id"], "name": chat_data["name"]})
        # 3. chat上创建一个会话
        session = use_chat.create_session(name="temp_session_ask")
        # 4. 使用会话进行提问
        # 返回的提问结果是流式
        response = session.ask(question = question,stream=True)
        # 接收总结果（流式返回的是增量，需要累加）
        result = ""
        # 流的每一部分的对象 part
        for part in response:
            # 数据存在对象中content上！！
            result += part.content
        # 5. 关闭提问的会话
        # chat -> 关闭 -》  session
        use_chat.delete_sessions(ids=[session.id])
        # 6. 返回结果
        return result
    except Exception as e:
        tb = traceback.format_exc()
        print(f"[ERROR] create_ask_delete 异常详情:\n{tb}")
        return f"提问失败，错误原因：{str(e)}"

if __name__ == '__main__':
    print(get_assistant_list())
    # print(create_ask_delete("文学知识助手", "罗马帝国衰亡的根本原因是什么？"))