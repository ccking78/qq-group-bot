import asyncio
import json
import httpx
import pytest
from qq_pilot.proxy import ProxyConfig, TextProxy, ModelError


def test_deepseek_non_thinking_payload_and_null_tool_fields():
    calls=[]
    def reply(request):
        calls.append(request)
        body=json.loads(request.content)
        assert str(request.url)=='https://api.deepseek.com/chat/completions'
        assert body['model']=='deepseek-flash'
        assert body['thinking']=={'type':'disabled'}
        assert 'tools' not in body and body['stream'] is False
        assert 'reasoning_content' not in str(body)
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':'合成回答','reasoning_content':'private synthetic reasoning','tool_calls':None,'function_call':None}}]})
    async def scenario():
        client=TextProxy(ProxyConfig('openai','https://api.deepseek.com','deepseek-flash','synthetic-key',thinking='disabled'),httpx.MockTransport(reply))
        try:assert await client.answer('合成问题')=='合成回答'
        finally:await client.close()
    asyncio.run(scenario())
    assert len(calls)==1


def test_openai_null_tool_fields_are_not_tool_requests():
    def reply(request):return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':'合成回答','tool_calls':None,'function_call':None}}]})
    async def scenario():
        client=TextProxy(ProxyConfig('openai','https://synthetic.proxy.test/v1','alias','synthetic-key'),httpx.MockTransport(reply))
        try:assert await client.answer('合成问题')=='合成回答'
        finally:await client.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('protocol,thinking',[('gemini','disabled'),('openai','enabled'),('openai','invalid')])
def test_unsupported_thinking_setting_rejected(protocol,thinking):
    with pytest.raises(ModelError):ProxyConfig(protocol,'https://synthetic.proxy.test/v1','alias','synthetic-key',thinking=thinking)
