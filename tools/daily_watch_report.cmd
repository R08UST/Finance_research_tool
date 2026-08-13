@echo off
REM Windows entrypoint for the daily 002050 watch report. Calls the WSL runner.
wsl.exe -e bash -lc "cd '/mnt/c/Users/Jiaqi Jiang.DESKTOP-AAG6463/Documents/code/Finance_research_tool' && bash tools/daily_watch_report.sh"
