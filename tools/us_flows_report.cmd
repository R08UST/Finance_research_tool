@echo off
REM Windows entrypoint for the weekly US flows report. Calls the WSL runner.
wsl.exe -e bash -lc "cd '/mnt/c/Users/Jiaqi Jiang.DESKTOP-AAG6463/Documents/code/Finance_research_tool' && bash tools/watch_us_flows.sh"
