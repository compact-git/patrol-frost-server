# Patrol Frost Server v1.1.0

メールボックスを数分おきに**見回って**、迷惑メールを片付ける常設サーバー用の部品です。
利用者それぞれが、自分のメールアドレスとパスワードで画面に入り、自分のメールの見回りを設定します。
単体でも動きますが、基本は [Multi Frost Server](https://github.com/compact-git/multi-frost-server) に同梱して使う想定です。

- メールソフトやスマホの設定は変えずに使えます(サーバーが横からメールボックスを見回ります)
- **IMAP** と **POP** に対応(登録のときに選びます)。POP では使えない動作は、画面でグレーになります
- **Gmail** に対応(アプリパスワード。作り方は画面に出ます)。**Microsoft のアカウント(Outlook.com など)には対応しません**
- 迷惑メールの判定は [rspamd](https://rspamd.com)(点数・ブラックリスト・なりすまし確認・利用者ごとの学習)
- ルールは「差出人・件名・本文・点数など」の条件と動作の組み合わせ。動作は「[spam] フラグ」「件名に [spam]」「迷惑メールフォルダへ」「ゴミ箱へ」「すぐに削除」「記録だけ」「通す」
- 使い方の説明は画面にすべて載せています(取扱説明書はありません)

## 画面

| 画面 | アドレス | 入り方 |
|---|---|---|
| 個人用画面 | `http://<サーバー>:8585/` | 利用者のメールアドレスとパスワード(実際にメールサーバーへログインして確かめます) |
| 管理者画面 | `http://<サーバー>:8585/admin` | 管理パスワード(はじめて開いたときに決める) |

管理者からも、利用者のメールの中身・履歴・ルール・パスワードは見えません。

## 使うポート

| ポート | 用途 | 外(Pi)に出すか |
|---|---|---|
| **8585**(TCP) | 画面(個人用・管理者) | 出す(`.env` の `PFS_PORT` で変更可) |
| 11333 / 11334 | 判定エンジン(rspamd)の受け口 | 出さない(Docker の内部だけ) |
| 6379 | 学習データ(Valkey) | 出さない(filter コンテナの中だけ) |
| 53 | 判定用 DNS(Unbound) | 出さない(filter コンテナの中だけ) |

Multi Frost Server が使うポート(80 / 8090 / 53 / 8053 / 8080 / 8081 / 8095 / 8096 / 8888 / 40772 / 25565 / 19132 / 25575 / 9443 / 443 / 992 / 5555 / 1194 / 500 / 4500 など)と重なりません。
Pi-hole の 53 番とも、filter コンテナの中の 53 番は別物なのでぶつかりません。

## 単体で入れる

Debian / Raspberry Pi OS 12(bookworm)以降、または Ubuntu 22.04 以降で:

```
curl -fsSL https://raw.githubusercontent.com/compact-git/patrol-frost-server/main/install.sh | sudo bash
```

- 入るのは `VERSION` の版のタグ(`v1.1.0`)です。タグがまだ無いときは main の最新を入れます
- 機種は自動で判定します(下の「対応する機種とメモリ」)
- Docker が無ければ入れます。置き場所は `/opt/patrol-frost-server`、データは `/opt/patrol-frost-server/data` です
- ポートを変えるときは `... | sudo bash -s -- --port 8586`
- もう一度実行すると更新になります(データと `.env` は残ります)
- 取り外し:`cd /opt/patrol-frost-server && sudo docker compose down` のあと、フォルダを消します(データも消えます)

入れたら、まず管理者画面(`/admin`)で管理パスワードを決め、利用者に個人用画面(`/`)のアドレスを伝えます。

### 対応する機種とメモリ

| OS | 例 | メモリの設定 |
|---|---|---|
| 64bit(arm64・x86_64) | Pi 4 / Pi 5 の 64bit 版 Raspberry Pi OS、Debian の PC | 標準(standard):見回り 256MB・判定エンジン 640MB・学習データ 192MB |
| 32bit の ARM(armv7l / armhf) | Pi 2 / 3 / 4 の 32bit 版 Raspberry Pi OS(bookworm 以降) | 節約(lite):見回り 160MB・判定エンジン 384MB・学習データ 96MB(**動作未確認**) |
| メモリが 1.5GB 未満の機種 | Pi 3(1GB)など | 64bit でも節約(lite) |

- OS の種類で判定します(64bit のカーネルで 32bit の OS を動かしている Pi も 32bit として扱います)
- ARMv6 の機種(Pi Zero・Pi 1)と 32bit の PC(i386)には対応しません
- 古い OS(Raspberry Pi OS の buster・bullseye など、Debian 11 以前)には入れられません。配布元が使えないことと、32bit の古い OS では新しいコンテナが時刻まわりの制限で正しく動かないためです。導入スクリプトが最初に理由を出して止まります
- メモリが 900MB 未満の機種(Pi Zero 2 W など)は、`--force` を付けたときだけ入れます
- 32bit では、迷惑メールの判定に使う高速な照合ライブラリ(Vectorscan)が使えないため、判定が 64bit より遅くなります
- 自動の判定を変えるときは `--profile standard` か `--profile lite`(`.env` の `PFS_PROFILE`・`PFS_APP_MEM`・`PFS_FILTER_MEM`・`PFS_VALKEY_MEM` を書き換えます)

## Multi Frost Server への組み込み

同じ `compose.yml` を、`.env` の値を変えて使います。

| 変数 | 組み込み時の例 | 意味 |
|---|---|---|
| `PFS_PROJECT` | `mfs-patrol` | compose のプロジェクト名 |
| `PFS_PREFIX` | `mfs-patrol` | コンテナ名の頭(`mfs-patrol-app` / `mfs-patrol-filter`) |
| `PFS_DATA_DIR` | `/var/lib/multi-frost-server/patrol` | データの置き場所 |
| `PFS_PORT` | `8585` | 画面のポート |
| `PFS_ADMIN_PASSWORD` | Multi Frost Server が決めた値 | 管理パスワードを決め打ちにする(画面からは変えられなくなる) |
| `PFS_TRUST_PROXY` | `1`(Cloudflare Tunnel の後ろに置くとき) | ログイン失敗の回数を利用者の IP ごとに数える |

## 設定(.env)

`.env.example` を `.env` にコピーして使います(`install.sh` は自動で作ります)。

- `PFS_BIND=127.0.0.1` にすると、Pi の中からしか画面を開けなくなります(Cloudflare Tunnel だけで公開するとき)
- `PFS_DNS_FORWARD`:家の回線で外への DNS(53 番)が止められているときだけ、転送先の DNS を入れます。公開 DNS(8.8.8.8 など)を入れると、ブラックリスト(Spamhaus など)が答えなくなるので、ルーターかプロバイダーの DNS を入れてください

## 外への公開

個人用画面は**メールのパスワードを受け取る画面**です。インターネットに出すときは、必ず https(Cloudflare Tunnel など)を通してください。家の中や VPN だけで使うなら、公開は要りません。
ログインの失敗が続くと、15 分ほど受け付けを止めます(IP ごと・メールアドレスごと)。

## しくみ

```
┌──────────────── Docker ────────────────────────────────┐
│ app(pfs-app)    見回り・ルール・画面(Python)            │──→ 利用者のメールサーバー(IMAP / POP)
│   ↓ 内部ネットワーク                                      │
│ filter(pfs-filter) rspamd(判定)+ Valkey(学習)+ Unbound(DNS) │──→ 公開ブラックリスト(DNSBL)など
└────────────────────────────────────────────────────────┘
画面:8585 番だけを Pi に出す
```

- IMAP:受信箱の新しいメールを、既読にせずに調べます。動作のあと、件名を書き換えたメールには `X-Patrol-Frost` ヘッダーを付けて、二重に調べないようにしています
- POP:サーバーに残っている新しいメール(UIDL)を調べ、「すぐに削除」のものだけ消して QUIT で確定します。途中で切れたときは削除を取り消し、次の見回りでやり直します
- パスワードは、見回り用に暗号化したもの(鍵は `data/app/secret.key`)と、本人確認用のハッシュ(scrypt)で保存します
- ログインに 3 回続けて失敗したアカウントは見回りを止め、利用者が新しいパスワードでログインし直すと再開します
- 点数の付け方:送信元の確認(SPF・DKIM・DMARC・ARC)に**合格**したときと、信頼できる送信元の一覧(DNSWL・Mailspike)に載っているときのマイナス点は 0 にしています(迷惑メール業者も合格・掲載されていることが多く、迷惑メールがマイナス点になるのを防ぐため)。確認に**失敗**したときと、ブラックリストに載っているときのプラス点はそのままです。設定は `filter/rspamd/local.d/` の `policies_group.conf`・`rbl_group.conf`・`composites.conf` です
- 学習(ベイズ)は利用者ごとに分かれていて、迷惑メールとふつうのメールをそれぞれ 10 通以上教えると判定に使われます。個人用画面の「状況」と「履歴」に、学習の進み具合を表示します

## データとバックアップ

`data/app`(アカウント・ルール・履歴・暗号化の鍵)と `data/filter`(学習データ)です。バックアップは `data` フォルダごと保存してください。`secret.key` を無くすと、保存したパスワードが読めなくなります(利用者がログインし直せば直ります)。

## 実機での確認の状況(v1.1.0)

v1.0.0 から正式版です。見回り・判定・画面の動作は、Linux 環境で Dovecot(IMAP / POP)と rspamd 3.8 を使って確かめています。次の項目は実機でまだ確かめていないため、問題が見つかったら更新で直します。

- [ ] Raspberry Pi 5 でのコンテナの作成(`debian:trixie-slim` から rspamd・Unbound・Valkey・Python を入れる)と起動
- [ ] filter コンテナの中の Unbound で、公開ブラックリスト(Spamhaus など)の問い合わせが通ること(管理者画面の「状況」と、履歴の「点数の内訳」で確認)
- [ ] Gmail(IMAP / POP、アプリパスワード):[spam] ラベル・迷惑メールへ移動・ゴミ箱・件名の書き換え
- [ ] ロリポップなどのレンタルサーバー、プロバイダーのメール(POP)での動作と、サーバーの自動検出
- [ ] Multi Frost Server と同じ Pi での同居(メモリ:app 256MB・filter 640MB が上限)
- [ ] 32bit 版 Raspberry Pi OS(armhf)での導入と、節約の設定(lite)での動作

## ライセンス

MIT License、Copyright (c) compact。使っているソフトウェアのライセンスは [THIRD_PARTY.md](THIRD_PARTY.md) と、画面の「ライセンス」にあります。
本ソフトはサポートしません。自己責任でご利用ください。
