' Launches the daily watch report .cmd with no visible console window.
' Window style 0 = hidden; False = don't wait for it to finish.
CreateObject("WScript.Shell").Run _
  "cmd /c ""C:\Users\Jiaqi Jiang.DESKTOP-AAG6463\Documents\code\Finance_research_tool\tools\daily_watch_report.cmd""", 0, False
