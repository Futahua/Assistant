import os
import sys
import time
import json
import asyncio
from pathlib import Path

# Add paths to make sure we can import modules
_SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.append(str(_SCRIPT_DIR))

RELAY_IN = _SCRIPT_DIR / "antigravity_in.json"
RELAY_OUT = _SCRIPT_DIR / "antigravity_out.json"
DEVTOOLS_PORT_FILE = Path(r"C:\Users\admin\AppData\Roaming\Antigravity\DevToolsActivePort")

def log(msg):
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{timestamp}] [ActionLayer] {msg}")
    sys.stdout.flush()

async def get_devtools_port():
    if not DEVTOOLS_PORT_FILE.exists():
        return None
    try:
        lines = DEVTOOLS_PORT_FILE.read_text(encoding="utf-8").splitlines()
        if lines:
            return int(lines[0].strip())
    except Exception as e:
        log(f"Error reading DevTools port: {e}")
    return None

async def run_desktop_action(action, command, req_id):
    port = await get_devtools_port()
    if not port:
        raise RuntimeError("Antigravity desktop app is not running (DevTools port file not found).")
        
    from playwright.async_api import async_playwright
    
    async with async_playwright() as p:
        log(f"Connecting to Antigravity desktop app on port {port}...")
        browser = await p.chromium.connect_over_cdp(f"http://localhost:{port}")
        try:
            context = browser.contexts[0]
            if not context.pages:
                raise RuntimeError("No active pages found in Antigravity app.")
            page = context.pages[0]
            log(f"Connected to page: {page.url}")
            
            if action == "status":
                title = await page.title()
                url = page.url
                return f"Antigravity editor is online and healthy.\n• Title: `{title}`\n• DevTools CDP Port: `{port}`\n• URL: `{url}`"
                
            elif action == "new-chat":
                # Find and click "New Conversation" button
                new_chat_btn = page.locator("div[role='button']:has-text('New Conversation')").first
                if await new_chat_btn.count() == 0:
                    new_chat_btn = page.locator("text=New Conversation").first
                    
                if await new_chat_btn.count() > 0:
                    log("Clicking 'New Conversation' button...")
                    await new_chat_btn.click()
                    await asyncio.sleep(2.0)
                    return "Successfully started a fresh conversation in Antigravity."
                else:
                    # Fallback: reload page
                    log("New Conversation button not found. Reloading page...")
                    await page.reload()
                    await asyncio.sleep(3.0)
                    return "Successfully reloaded and reset the Antigravity workspace session."
                    
            elif action == "history":
                js_code = """
                () => {
                    const bubbles = document.querySelectorAll('div.leading-relaxed.select-text');
                    if (bubbles.length === 0) return "No conversation history found.";
                    
                    const lca = (elements) => {
                        if (elements.length === 0) return null;
                        if (elements.length === 1) return elements[0].parentElement;
                        const paths = elements.map(el => {
                            const path = [];
                            let p = el;
                            while (p) {
                                path.push(p);
                                p = p.parentElement;
                            }
                            return path.reverse();
                        });
                        let common = null;
                        for (let i = 0; i < paths[0].length; i++) {
                            const node = paths[0][i];
                            if (paths.every(path => path[i] === node)) {
                                common = node;
                            } else {
                                break;
                            }
                        }
                        return common;
                    };
                    
                    const container = lca(Array.from(bubbles));
                    if (!container) return "No conversation history found.";
                    
                    const children = Array.from(container.children);
                    const turns = [];
                    for (let child of children) {
                        const assistantBubble = child.querySelector('div.leading-relaxed.select-text');
                        if (assistantBubble) {
                            turns.push({ role: "Assistant", text: assistantBubble.innerText.trim() });
                        } else {
                            const text = child.innerText.trim();
                            if (text) {
                                turns.push({ role: "User", text: text });
                            }
                        }
                    }
                    return turns;
                }
                """
                turns = await page.evaluate(js_code)
                if isinstance(turns, str):
                    return turns
                    
                transcript_parts = ["# Antigravity Conversation History\n"]
                for turn in turns:
                    role = turn["role"]
                    text = turn["text"]
                    transcript_parts.append(f"### **{role}**\n{text}\n")
                return "\n".join(transcript_parts)
                
            else: # default: prompt
                # 1. Locate the contenteditable input area
                input_selector = "[contenteditable]"
                editable = page.locator(input_selector).first
                
                # Wait for the input area to be visible and interactive
                await editable.wait_for(state="visible", timeout=10000)
                
                # 2. Type the command
                log("Focusing input area...")
                await editable.click()
                
                # Clear existing text if any (simulate Ctrl+A and Backspace)
                await page.keyboard.press("Control+A")
                await page.keyboard.press("Backspace")
                
                log(f"Typing prompt: {command[:100]}...")
                await page.keyboard.insert_text(command)
                
                # 3. Submit the prompt
                log("Submitting prompt (Enter)...")
                await page.keyboard.press("Enter")
                
                # 4. Wait for submission to start
                await asyncio.sleep(2.0)
                
                # 5. Monitor response generation
                log("Monitoring response generation...")
                response_selector = "div.leading-relaxed.select-text"
                
                last_text = ""
                stable_ticks = 0
                max_wait_ticks = 1200 # 10 minutes max wait
                
                for tick in range(max_wait_ticks):
                    await asyncio.sleep(0.5)
                    
                    # Check if input is unlocked (indicates execution finished)
                    is_editable = await editable.get_attribute("contenteditable")
                    
                    # Get current text of the latest response bubble
                    try:
                        response_locator = page.locator(response_selector).last
                        current_text = await response_locator.inner_text()
                    except Exception:
                        current_text = ""
                        
                    if current_text and current_text == last_text:
                        stable_ticks += 1
                    else:
                        stable_ticks = 0
                        last_text = current_text
                        
                    # If text is stable for 3.0s (6 ticks) and the input box is unlocked, we are done
                    if stable_ticks >= 6 and (is_editable == "true" or not is_editable):
                        log("Response generation complete (stable text & input unlocked).")
                        break
                else:
                    log("Warning: Response generation timed out. Capturing current text.")
                    
                # Read final text
                response_locator = page.locator(response_selector).last
                final_response = await response_locator.inner_text()
                
                if not final_response:
                    raise RuntimeError("Empty response received from Antigravity agent.")
                    
                return final_response
        finally:
            await browser.close()

async def poll_queue():
    log("Desktop Action Layer initialized. Monitoring queue...")
    while True:
        await asyncio.sleep(1.0)
        
        if not RELAY_IN.exists():
            continue
            
        try:
            data = json.loads(RELAY_IN.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            continue
            
        if data.get("status") != "pending":
            continue
            
        req_id = data.get("id")
        action = data.get("action", "prompt")
        command = data.get("command", "")
        log(f"Detected pending request {req_id} ({action}): '{command[:80]}'")
        
        # 1. Update status to running
        try:
            data["status"] = "running"
            RELAY_IN.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError as e:
            log(f"Failed to update input status: {e}")
            continue
            
        # 2. Execute command
        try:
            output = await run_desktop_action(action, command, req_id)
            
            # 3. Write success output
            RELAY_OUT.write_text(json.dumps({
                "id": req_id,
                "status": "completed",
                "output": output,
                "timestamp": time.time()
            }, indent=2), encoding="utf-8")
            
            # Update input file status
            data["status"] = "completed"
            RELAY_IN.write_text(json.dumps(data, indent=2), encoding="utf-8")
            log(f"Successfully processed request {req_id}")
            
        except Exception as err:
            log(f"Failed to process request {req_id}: {err}")
            
            # Write error output
            RELAY_OUT.write_text(json.dumps({
                "id": req_id,
                "status": "failed",
                "error": str(err),
                "timestamp": time.time()
            }, indent=2), encoding="utf-8")
            
            # Update input file status
            data["status"] = "failed"
            RELAY_IN.write_text(json.dumps(data, indent=2), encoding="utf-8")

if __name__ == "__main__":
    try:
        asyncio.run(poll_queue())
    except KeyboardInterrupt:
        log("Desktop Action Layer stopped.")
