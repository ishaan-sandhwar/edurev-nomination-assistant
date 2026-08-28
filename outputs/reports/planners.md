# Stage E - planner comparison

Scenarios: mooc, internship, revenue-with-a-gap

```
planner         complete   correct   allowed   steps
----------------------------------------------------
deterministic      100%     100%     100%     7.3
```

## Per scenario

```
planner        scenario            done  steps  refused  skipped
-------------  ------------------  ----  -----  -------  -------
deterministic  mooc                yes   8      0        -      
deterministic  internship          yes   8      0        -      
deterministic  revenue-with-a-gap  yes   6      0        -      
```

complete = reached a draft and handed over.  
correct = every required step reached, nothing forbidden touched.  
allowed = share of tool calls the loop permitted; the rest were refused.  
steps = mean steps taken, refusals included.

```
Scenarios are fixtures and the course corpus is synthetic, so these are
task-shape numbers: they say whether a planner can drive the loop, not how
well it maps a real achievement. The ranking between planners is the result;
the absolute completion rate is a property of three hand-built cases.
```
