import asyncio
import sys
sys.path.insert(0, r'D:\LapSlop brotherhood\Programs\Assistant\discord\discord-bridge')
sys.path.insert(0, r'D:\LapSlop brotherhood\Programs\Assistant\discord')
from browser_automation.browser_manager import BrowserManager
from browser_automation.config import BrowserConfig

async def main():
    cfg = BrowserConfig()
    mgr = BrowserManager(cfg)
    await mgr.start()
    result = await mgr.query('claude', 'whats up on the agenda for today?', new_conversation=False)
    print(f'SUCCESS={result.success}')
    if result.response:
        safe = result.response.encode('utf-8', errors='replace').decode('utf-8', errors='replace')
        print(f'RESPONSE={safe[:2000]}')
    if result.error:
        safe = result.error.encode('utf-8', errors='replace').decode('utf-8', errors='replace')
        print(f'ERROR={safe}')
    print(f'SESSION={result.session_id}')
    await mgr.close()

asyncio.run(main())
