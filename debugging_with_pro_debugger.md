# Debugging with Pro Debugger

A concise guide for AI agents using the pro-debugger MCP to debug Python code.

## Quick Start

1. **Start session** with module mode for any script with imports:
   ```
   pro_start_session(target_file="module.path", working_directory="/project", python_path=["/project"], module=true)
   ```

2. **Check session status** immediately after start:
   ```
   pro_list_sessions()
   ```
   - `paused` = ready to debug
   - `terminated` = failed to start (check module path)

3. **Set breakpoints FIRST** (10-30 depending on complexity):
   ```
   pro_set_breakpoint(session_id, filename="/full/path.py", line_number=42)
   ```

4. **Step through initial lines** to verify execution:
   ```
   pro_step(session_id, step_type="step", count=5)
   ```

5. **Add watches** for key variables:
   ```
   pro_watch(session_id, action="add", expression="variable_name")
   ```

6. **Continue to breakpoint**:
   ```
   pro_step(session_id, step_type="continue")
   ```

7. **Inspect and iterate**:
   ```
   pro_inspect(session_id, expression="variable")
   pro_execute(session_id, command="where")
   ```

## Rules Not to Break

1. **ALWAYS use `module=true`** for scripts with package imports
2. **ALWAYS check session status** after starting - don't assume success
3. **ALWAYS use full absolute paths** for breakpoints
4. **SET BREAKPOINTS BEFORE CONTINUING** - set them while paused at line 1
5. **STEP FIRST, CONTINUE LATER** - step 5 lines to catch early errors
6. **SET MORE BREAKPOINTS THAN YOU THINK** - minimum 10, up to 30 for complex code
7. **NEVER assume a variable exists** - always check with inspect first
8. **USE where COMMAND** when unsure of location - current_file/line can be null
9. **CHECK OUTPUT AFTER EACH STEP** - errors appear in step output
10. **TERMINATE SESSIONS** when done - don't leave orphaned debuggers

## Breakpoint Strategy

### Where to Set Breakpoints
- Function entry points (first line after `def`)
- Before and after critical operations
- Loop entry and exit points
- Exception handlers (`except` blocks)
- Return statements
- Before any external API calls
- After data transformations
- Conditional branches (both sides of `if/else`)

### Conditional Breakpoints
```
pro_set_breakpoint(session_id, filename, line, condition="len(data) == 0")
```
Use conditions to catch specific failure scenarios without stopping on every iteration.

## Common Patterns

### Debugging a Test Failure
1. Set breakpoints at test setup, the failing assertion, and relevant functions
2. Step through to understand data flow
3. Watch the variables mentioned in the error message
4. Inspect state just before the assertion fails

### Debugging Data Pipeline
1. Set breakpoints at: input, each transform, validation, output
2. Watch: input data shape/type, intermediate results, error counters
3. Use conditional breakpoints for edge cases: `len(data) == 0`, `value is None`

### Debugging Import/Initialization Errors
1. Start with `module=true`
2. Step through first 10 lines carefully
3. Watch for `ModuleNotFoundError` in output
4. Check `python_path` includes all necessary directories

## Troubleshooting

| Problem | Solution |
|---------|----------|
| Session terminates immediately | Wrong module path or import error. Check `python_path`. |
| Breakpoint not hit | Verify full absolute path. Use `pro_execute(command="break")` to list all. |
| Variables show as undefined | You're in wrong scope. Use `where` to check stack frame. |
| Step doesn't respond | Long operation running. Use `pro_status` to check. |
| Count parameter ignored | Ensure count > 1 and using STEP or NEXT (not CONTINUE). |

## Lessons Learned

<!--
This section is updated by agents who discover debugging insights.
To add a lesson: append a bullet point with date and brief description.
Only add genuinely useful insights that prevent issues.
Keep entries concise - one line each.
-->

- **2026-01-29**: Always verify session is `paused` not just `success=true` before setting breakpoints
- **2026-01-29**: For multiprocess code, debug the main process first, then child processes separately
- **2026-01-29**: When debugging async code, breakpoints in coroutines require the event loop to be running

---
*Last updated: 2026-01-29*
