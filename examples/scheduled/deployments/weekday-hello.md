---
name: weekday-hello
description: Asks the hello agent for a short summary of a repository every weekday morning.
agent: hello
environment: default
repository: {url: https://github.com/octocat/Hello-World, push: "off"}
schedule: {cron: "0 9 * * 1-5", timezone: America/Chicago}
context: {audience: new contributors, sentences: 3}
---

Read the README of the repository and summarize what the project is in three sentences.
