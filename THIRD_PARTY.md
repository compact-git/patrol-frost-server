# 外部ソフトウェア

Patrol Frost Server(MIT、Copyright (c) compact)は、次のソフトウェアを使います。
コンテナを作るときに Debian の公式パッケージから取得し、このリポジトリには同梱していません。画面の「ライセンス」にも同じ一覧を出しています(`app/patrol/static/licenses.json`)。

| ソフトウェア・サービス | 使いみち | ライセンス | 配布元 |
|---|---|---|---|
| rspamd(Copyright (c) Vsevolod Stakhov) | 迷惑メールの判定(点数・学習) | Apache License 2.0 | https://rspamd.com |
| Unbound(Copyright (c) NLnet Labs) | 判定用の DNS(ブラックリストの問い合わせ) | BSD 3-Clause | https://nlnetlabs.nl/projects/unbound/ |
| Valkey(Copyright (c) Valkey contributors(一部 Redis Ltd.)) | 学習データの保存 | BSD 3-Clause | https://valkey.io |
| Python(Copyright (c) Python Software Foundation) | 見回り・画面の実行 | PSF License | https://www.python.org |
| cryptography(python3-cryptography)(Copyright (c) Individual contributors) | 保存するパスワードの暗号化 | Apache License 2.0 / BSD 3-Clause(どちらか) | https://cryptography.io |
| Debian(debian:trixie-slim と各パッケージ)(Debian プロジェクトと各作者) | コンテナの土台(rspamd・Unbound・Valkey・Python などは Debian のパッケージを使用) | 各パッケージのライセンス(/usr/share/doc/*/copyright) | https://www.debian.org |
| dns-root-data(IANA) | DNS のルートサーバーの一覧 | 公開データ(Debian パッケージの表示に従う) | https://www.iana.org/domains/root/files |
| Ollama(Copyright (c) Ollama) | Pi の上の AI(入れたときだけ。ollama/ollama のコンテナ) | MIT | https://ollama.com |
| Qwen3.5(0.8B / 2B / 4B)(Copyright (c) Alibaba Cloud / Qwen Team) | Pi の上の AI のモデル(管理者が取得したときだけ) | Apache License 2.0 | https://huggingface.co/Qwen |
| Google Gemini API(Google LLC) | クラウドの AI(管理者がキーを入れ、利用者が同意したときだけ) | Google の利用規約(Gemini API 追加利用規約) | https://ai.google.dev |
| Groq API(Groq, Inc.) | クラウドの AI(管理者がキーを入れ、利用者が同意したときだけ) | Groq の利用規約 | https://groq.com |
| Docker / Docker Compose(Copyright (c) Docker, Inc.) | コンテナの実行(このソフトには含まれません) | Apache License 2.0 | https://www.docker.com |

- rspamd は判定のときに、インターネットの公開ブラックリスト(Spamhaus などの DNSBL)と、rspamd プロジェクトの公開照合サーバー(fuzzy)に問い合わせます。これらは各提供元の利用条件に従います(多くは、個人や小規模・非商用の利用は無料。商用や大量の問い合わせは有料の契約が必要な場合があります)。
- rspamd などが内部で使うライブラリ(LuaJIT・Hyperscan/Vectorscan・ICU など)のライセンスは、コンテナ内の各 Debian パッケージの著作権表示(/usr/share/doc/<パッケージ名>/copyright)に従います。
- Gmail・Google は Google LLC の、Microsoft・Outlook は Microsoft Corporation の商標です。このソフトはそれらの会社とは関係ありません。
- クラウドの AI(Gemini・Groq)を選んだ利用者のメール(差出人・件名・本文の先頭)は、各社のサーバーに送られます。無料枠の条件(送った内容の扱い・回数の上限)は各社が決め、変わることがあります。
- 本ソフトはサポートしません。自己責任でご利用ください。
