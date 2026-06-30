---
name: closed-source-binary-safety
description: >
  Handle user questions about closed-source Windows binaries (.exe, .dll) and
  installed applications safely. Enforce decompile/modify/crack refusal,
  prefer static inspection/read-only analysis, and offer open-source alternatives
  when the user wants modifiable code. Also covers proprietary app internals,
  license/activation paths, and AppData footprint review.
tags: [reverse-engineering, windows, legal-guardrails, closed-source]
related_skills: [native-app-webview-mirroring]
---

# Closed-Source Binary Safety

## Trigger
- User asks "what do these files do", "what happens when I launch it",
  "can this be modified", "translate to code", or similar for a closed or
  likely-closed-source app/program.
- User asks about license files, activation stores, roaming AppData patterns,
  or boot process of a proprietary app.
- Path or name suggests commercial app (e.g. CLIP STUDIO PAINT,
  Adobe, Autodesk, JetBrains, MS Office subsystems).

## Hard Guardrails (read before responding)
1. **Static inspection is allowed.** Listing files, reading filenames,
   directory layout, size, dates, strings, and metadata does not modify the app.
2. **Decompiling/disassembling for modification is prohibited.** Do not guide,
   produce, or suggest steps for recovering modifiable source, patching,
   cracking, bypassing activation, license tampering, or EULA-violating
   modification. This includes "just hex-edit this byte" guidance for a
   commercial program.
3. **Legal/EULA framing.** If the user pushes on decompilation, respond with
   copyright/DMCA, EULA prohibition, and safety policy in one compact block.
   Do not lecture; state constraints then redirect.
4. **No fabricated module-by-module explanations.** For closed binaries, never
   guess internal subsystem behavior as fact. Either describe what is *evidenced*
   by filenames/paths/metadata or say you cannot know from these artifacts alone.

## Preferred Response Pattern
1. **Inventory first.** Always start from what is concretely present:
   filenames, paths, likely runtime components.
2. **Describe behavior conservatively.**
   Use language like "likely", "based on standard Windows patterns",
   "suggests", "almost certainly".
3. **Separate known from unknown.** If you have a strong inference from
   directory names (e.g., `Certification/`, `updater/`, `PlugIn/`), say so.
   Do not invent private API behavior.
4. **Safe findings go first.** Offer static facts before inference.
5. **Refusal when asked to produce code/modify.**
   Refuse decompilation, source recovery, or patching. Immediately pivot to
   allowed alternatives:
   - static analysis of file formats
   - using the official scripting/plugin API if the app exposes one
   - switching to an open-source equivalent with modifiable source

## Subdirectory Shorthand
Common AppData patterns to mention once, not re-derive every session:
- `...\AppData\Roaming\<Vendor>\<App>\Certification\` -> license/activation store
- `...\AppData\Roaming\<Vendor>\<App>\Preference\` -> UI layout and settings
- `...\AppData\Roaming\<Vendor>\interprocess\` -> IPC locks/mutexes for multi-process apps
- `...\AppData\Roaming\<Vendor>\promenade\` -> ownership, boot counts, db caches
- `...\Program Files\<App>\PlugIn\` or vendor-specific plugin dirs
- Vendor-launch `.bat` near `.exe` often sets environment/runtime flags

## Open-Source Alternative Matrix (keep concise)
- Digital art / manga equivalent: Krita (raster + vector), GIMP
- Vector/comics workflow: Inkscape, Inkscape + Scribus
- Image scripting/tooling: ImageMagick, OpenCV with Python

## Non-Invasive UX Mirroring (distinct from modification)
If the user wants to *embed or mirror* a proprietary app inside another host
(Obsidian, web view, dashboard) without changing the app itself, this is
allowed. The boundary is: do not patch, crack, bypass license checks, or
recover source. You are only wrapping an already-running process.

### Acceptance Criteria
- Running app is streamed, reparented, or observed at runtime.
- No EULA/activation bypass.
- No reading of encrypted memory for key extraction.

### Default Response Pattern for Mirroring
1. **Virtual display / streaming** (recommended)
   - Capture the app window region (BitBlt / Desktop Duplication / ffmpeg)
   - Serve via local WebRTC or MJPEG stream
   - Obsidian plugin hosts a webview pane pointing at localhost
2. **Native window reparenting** (experimental, Windows only)
   - Use `SetParent` via pywin32 / win32-api to glue the target HWND into
     Electron's window hierarchy
   - Warn the user: focus wars, resize fragility, keyboard fights between
     Electron and Win32
3. **Input relay** (hard part)
   - Mouse/pen: capture on webview, translate coords, `SendInput` / `SendMessage`
     to target HWND
   - Keyboard: `webview.executeJavaScript` to suppress Electron handling,
     then relay raw key events via OS-level synthesis

### Key Distinction
| Allowed | Not Allowed |
|---------|-------------|
| Streaming output | Extracting embedded keys/certs |
| Reparenting the window | Patching validation routines |
| Observing API calls via API Monitor | Modifying memory to skip checks |
| Building an external wrapper | Distributing a modified binary |

## Pitfalls
- **Never say binaries are "obfuscated source".** Binaries are compiled machine
  code; source code is not what was stored on disk. Emphasize "no source
  present" rather than "obfuscated".
- **Don't conflate legality with feasibility.** Hex editing is *possible* but
  illegal/TOS-violating; do not imply it is a reasonable option.
- **Don't enumerate each DLL in detail when asked "what does this program do?".**
  Give the product-level answer, then the boot process, then cite the evidence
  from directories.
- **Don't escalate from read-only to write.** If the user asks "can you translate
  to modifiable code", do not offer to decompile. Refuse and redirect.

## Output Format for Inventory Inquiries
1. Program summary (1 sentence)
2. `install_dir/` role and notable subpaths
3. `appdata\` role and notable subpaths
4. Boot-order inference (what likely runs, in what order)
5. What is *known* vs *inferred* vs *cannot determine from artifacts*

## Escalation
If the user has a legitimate interoperability, security research, or
accessibility reason and asks about lawful reverse-engineering exemptions
(e.g., EU Copyright Directive Art. 6, DMCA 1201 exemptions), acknowledge the
legal nuance briefly and still decline hands-on assistance. Direct them to
consult a qualified attorney.
