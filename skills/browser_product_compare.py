from talaria.providers.base import ToolSpec

import asyncio
import os
import threading


def browser_product_compare(task: str, max_steps: int = 25) -> str:
    """Use Browser Use native ChatOpenAI with strict JSON output for product research."""
    if not task.strip(): return 'ERROR: task must not be empty.'
    api_key=os.environ.get('BROWSER_USE_API_KEY','').strip()
    base_url=os.environ.get('BROWSER_USE_BASE_URL','').strip()
    model=os.environ.get('BROWSER_USE_MODEL','').strip()
    if not api_key:return 'ERROR: BROWSER_USE_API_KEY is not configured.'
    if not base_url:return 'ERROR: BROWSER_USE_BASE_URL is not configured.'
    if not model:return 'ERROR: BROWSER_USE_MODEL is not configured.'
    out=[]; errors=[]
    async def run_agent():
        from browser_use import Agent, ChatOpenAI
        try:
            llm=ChatOpenAI(model=model,api_key=api_key,base_url=base_url,temperature=0,response_format={'type':'json_object'})
        except TypeError:
            llm=ChatOpenAI(model=model,api_key=api_key,base_url=base_url,temperature=0)
        agent=Agent(task=(task.strip()+'\n\nReturn only the required Browser Use action object as valid JSON. No markdown, explanation, or text before or after JSON. Research only public pages. Do not log in, purchase, submit forms, solve CAPTCHA, or bypass access restrictions. For the final answer provide a concise Russian comparison with exact prices, specifications, URLs, checked time, and confidence; do not guess missing values.'),llm=llm)
        history=await agent.run(max_steps=max(1,min(int(max_steps),50)))
        final=history.final_result() if hasattr(history,'final_result') else history
        out.append(str(final) if final is not None else 'Browser Use finished without a final result.')
    def worker():
        try:asyncio.run(run_agent())
        except Exception as e:errors.append(e)
    t=threading.Thread(target=worker,daemon=True);t.start();t.join(300)
    if t.is_alive():return 'ERROR: Browser Use timed out after 300 seconds. Stop the browser process before retrying.'
    if errors:
        msg=str(errors[0])
        if 'response_format' in msg or 'Unsupported' in msg:return 'ERROR: ChadGPT endpoint does not support strict JSON response_format. Remove response_format or use a provider with JSON mode.'
        return 'ERROR: Browser Use failed: '+msg
    return out[0] if out else 'ERROR: Browser Use returned no result.'

TOOLS=[ToolSpec(name='browser_product_compare',description='Uses Browser Use with a configured OpenAI-compatible provider and strict JSON output to research product pages, compare offers and recommend the best option with sources.',input_schema={'type':'object','properties':{'task':{'type':'string','description':'Product research/comparison task in natural language.'},'max_steps':{'type':'integer','description':'Maximum browser-agent steps, 1-50. Default 25.'}},'required':['task']},handler=browser_product_compare)]
