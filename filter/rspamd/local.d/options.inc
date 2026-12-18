# DNS は同じコンテナの Unbound(自前で問い合わせる DNS)を使う。
# 迷惑メールのブラックリスト(Spamhaus など)は、Google DNS などの公開 DNS 経由だと答えないため。
dns {
  nameserver = ["127.0.0.1:53"];
  timeout = 2s;
  retransmits = 2;
}
dbdir = "/data/rspamd";
