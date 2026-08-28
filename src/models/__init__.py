"""Trained models, their datasets, and the code that fits and measures them.

One package per learned component. Everything a model needs to be reproduced -
its data generator, its baseline, its training loop and its evaluation - lives
beside it rather than being spread across the stage that consumes it.

- `doctype` - Stage A1: what kind of document each page of an evidence packet is.

Stage B is deliberately absent and always will be: its thresholds are published
and exact, so a model there would introduce error where none exists
(design rules §4).
"""
