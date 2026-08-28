# Stage E - planner comparison

Scenarios: mooc, internship, revenue-with-a-gap

```
planner                        complete   correct   allowed   steps
-------------------------------------------------------------------
deterministic                     100%     100%     100%     7.3
local[Qwen2.5-1.5B-Instruct]        0%       0%      60%     5.0
local[Qwen2.5-3B-Instruct]        100%      33%     100%     5.0
local[SmolLM2-1.7B-Instruct]        0%       0%      50%    10.0

The deterministic planner is the floor: 7.3 steps at 100% completion, and it costs nothing to run. A model planner has to beat that to be worth its complexity.
```

## Per scenario

```
planner                       scenario            done  steps  refused  skipped                                                                    
----------------------------  ------------------  ----  -----  -------  ---------------------------------------------------------------------------
deterministic                 mooc                yes   8      0        -                                                                          
deterministic                 internship          yes   8      0        -                                                                          
deterministic                 revenue-with-a-gap  yes   6      0        -                                                                          
local[Qwen2.5-1.5B-Instruct]  mooc                no    5      2        assemble_draft, list_missing_documents, stop_and_confirm                   
local[Qwen2.5-1.5B-Instruct]  internship          no    5      2        assemble_draft, list_missing_documents, stop_and_confirm                   
local[Qwen2.5-1.5B-Instruct]  revenue-with-a-gap  no    5      2        assemble_draft, list_missing_documents, stop_and_confirm                   
local[Qwen2.5-3B-Instruct]    mooc                yes   5      0        read_evidence                                                              
local[Qwen2.5-3B-Instruct]    internship          yes   5      0        read_evidence                                                              
local[Qwen2.5-3B-Instruct]    revenue-with-a-gap  yes   5      0        -                                                                          
local[SmolLM2-1.7B-Instruct]  mooc                no    9      2        stop_and_confirm                                                           
local[SmolLM2-1.7B-Instruct]  internship          no    9      2        stop_and_confirm                                                           
local[SmolLM2-1.7B-Instruct]  revenue-with-a-gap  no    12     11       assemble_draft, check_eligibility, list_missing_documents, stop_and_confirm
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
