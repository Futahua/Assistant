# BrowserManager Init Pitfall

## Symptom
```
Failed to initialize BrowserManager: type object 'BrowserConfig' has no attribute 'agent_notebook_path'
```

## Diagnostic Step
Read `browser_automation/config.py` and compare:
- Attributes actually defined on `BrowserConfig`
- Attributes passed during `BrowserManager` construction

This is a config-mapping bug, not a provider capability failure.

## Lesson
Treat this as a config mismatch to inspect, not evidence that Playwright/browser providers are unavailable.