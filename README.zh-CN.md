**警告：这些工具可能永久覆盖文件、删除本地会话或服务器上的邮件。我会先做一份可以恢复的备份，检查列出的条目，然后才使用明确的 `--run` 参数。**

# Local privacy sweep

[English](README.md) · 简体中文 · [Deutsch](README.de.md)

我用这五个脚本在选定的文件里查找文本，并检查我可能想删除的记录。扫描器可以搜索文本文件、压缩日志和 SQLite 表。提示词读取工具会在本地 Claude Code 和 Codex 历史中查找用户消息。三个会修改记录的脚本都默认以预览模式启动。

## 我用到的环境

我在一个新克隆的仓库根目录运行这些脚本。我在 macOS 26.2 上测试过，环境是 Python 3.14.6、支持 PCRE2 的 ripgrep 15.2.0 和 zstd 1.5.7。Codex 工具还会用到 lsof。IMAP 工具从 macOS 钥匙串读取一个通用密码，并连接我指定的邮件服务器。离线检查使用一次性记录和模拟邮箱。

## 先在副本上试

我在仓库根目录的 shell 里运行这个例子。它会创建一个临时文件夹，打印一条搜索结果，然后预览一次替换。最后一行检查原始字节在预览后没有变化。

```sh
sample_dir=$(mktemp -d)
mkdir "$sample_dir/notes"
printf '%s\n' 'fixture_marker' > "$sample_dir/notes/sample.txt"
printf '%s\n' '["fixture_marker"]' > "$sample_dir/terms.json"
printf '%s\n' '[["fixture_marker", "replacement"]]' > "$sample_dir/rules.json"
python3 -I -B scripts/scan.py --terms "$sample_dir/terms.json" --detail "$sample_dir/notes"
python3 -I -B scripts/scrub.py --rules "$sample_dir/rules.json" "$sample_dir/notes/sample.txt"
printf '%s\n' 'fixture_marker' | cmp - "$sample_dir/notes/sample.txt"
```

替换预览的最后一行应该是 `TOTAL 1 (dry run)`。我用下面的命令运行完整的离线检查。

```sh
python3 -I -B tests/smoke.py
```

## 我怎么检查结果

我把搜索词、规则和报告放在要扫描的文件夹之外。搜索结果里可能包含隐私文本。使用写入模式时，我会先关闭对应的应用。在预览和实际执行之间，其他进程可能改变选中的内容。批处理中途失败时，前面已经做的修改可能会保留。

在解读计数为零的结果之前，我会检查实际搜索过的路径，并阅读所有错误输出。被忽略的文件、二进制格式以及其他服务里的记录仍可能包含这些文本。输入格式、搜索范围以及允许写入的具体参数，我看脚本说明。[脚本说明](scripts/README.md)
