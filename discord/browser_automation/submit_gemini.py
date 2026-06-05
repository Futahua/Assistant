import asyncio
from playwright.async_api import async_playwright

async def main():
    print("Connecting to Playwright browser on port 9223...")
    async with async_playwright() as p:
        try:
            browser = await p.chromium.connect_over_cdp("http://localhost:9223")
            contexts = browser.contexts
            if not contexts:
                print("No contexts found!")
                return
            context = contexts[0]
            pages = context.pages
            gemini_page = next((p for p in pages if "gemini.google.com" in p.url), None)
            if not gemini_page:
                print("Gemini page not found!")
                return
                
            print("Found Gemini page. Dispatching input events and submitting...")
            
            # Run JS to trigger input/change events on the editor and click the send button
            await gemini_page.evaluate("""() => {
                const editor = document.querySelector('rich-textarea [contenteditable="true"]');
                if (editor) {
                    // Focus editor
                    editor.focus();
                    
                    // Dispatch input and change events
                    editor.dispatchEvent(new Event('input', { bubbles: true }));
                    editor.dispatchEvent(new Event('change', { bubbles: true }));
                    
                    console.log("Dispatched input and change events to editor.");
                } else {
                    console.log("Editor not found.");
                }
            }""")
            
            # Wait a moment
            await asyncio.sleep(1.0)
            
            # Try to click the send button
            send_btn = gemini_page.locator('button[aria-label="Send message"]').first
            if await send_btn.count() > 0:
                print("Clicking send button...")
                await send_btn.click(force=True)
                print("Click sent!")
            else:
                print("Send button not found.")
                
        except Exception as e:
            print("Error:", e)

if __name__ == "__main__":
    asyncio.run(main())
