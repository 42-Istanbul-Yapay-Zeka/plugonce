# plugonce

**MCP sunucunu bir kez ekle, bütün yapay zekâ araçlarında kullan. API anahtarların ayar dosyalarına yazılmasın.**

[English](README.md)

Claude Code, Codex, Gemini CLI ve Cursor'u yan yana kullanıyorsan her biri
[MCP](https://modelcontextprotocol.io) sunucularını ayrı bir dosyada, ayrı bir biçimde tutar. Çoğu zaman
anahtar da o dosyada açık yazıdır. plugonce tek bir liste tutar ve her araca yazar. Anahtar isteyen sunucu
`plugonce run` ile başlatılır; anahtar o anda işletim sisteminin anahtar kasasından okunur.

```console
$ plugonce apply
Claude Code  ~/.claude.json
  ! github  (conflict: added by hand; use --adopt github to replace it)
  = memory  (adopt: already identical, now managed)
Codex CLI  ~/.codex/config.toml
  + github  (add)
      + command: "~/.local/bin/plugonce"
      + args: ["run", "--list", "~/.config/plugonce/servers.toml", "github"]
  ...
left as they are: github. To replace them: --adopt github

dry run: nothing written. 2 file(s) would change. Run again with --write.
```

<sub>Gerçek çıktı, `...` olan yerler kısaltıldı; geçici bir ev klasöründe uydurma bir anahtarla alındı.</sub>

## Kurulum

Python 3.11 ya da üstü gerekir, ek paket gerekmez. PyPI'da yok, GitHub'dan kurulur:

```sh
uv tool install git+https://github.com/42-Istanbul-Yapay-Zeka/plugonce
# ya da
pipx install git+https://github.com/42-Istanbul-Yapay-Zeka/plugonce
```

`uvx` ya da `pipx run` ile değil, kalıcı kur. Araçlar plugonce'ı sonradan kendileri başlatır.

## Üç komutta başlangıç

```sh
plugonce import --write --store-secrets   # araçlarında zaten olanları listeye al
plugonce apply                            # neyin değişeceğini gör
plugonce apply --write                    # uygula (elle eklenmiş bir kaydın yerine yazmak için --adopt AD)
```

Sıfırdan başlıyorsan: `plugonce init`, gösterdiği dosyayı düzenle, sonra `plugonce apply`.
Liste biçimi ve örnekler [İngilizce README](README.md#the-list) içinde.

## Nasıl çalışır

- `apply` varsayılan olarak hiçbir şey yazmaz, sunucu sunucu farkı gösterir, gizli değerleri maskeler.
- Elle eklediğin sunuculara ve elle değiştirdiğin kayıtlara `--adopt AD` demeden dokunmaz.
- Elle eklenmiş ama listeyle aynı olan kayıt olduğu gibi sahiplenilir; listeden silersen araçtan da silinir.
- Her yazmadan önce yedek alır. `plugonce undo` son yazmayı geri alır.
- JSON dosyalarındaki yorumlar ve düzen korunur.
- `plugonce doctor` sunucuları başlatıp yanıt verip vermediklerine ve araçların listeyle uyumuna bakar.
- Yedekler dosyaların birebir kopyasıdır: eskiden açık yazılı bir anahtar varsa yedekte de durur.
  `plugonce backups --purge` siler. Açık yazılı durmuş anahtarı yenile.

## Desteklenen araçlar

| Ad | Araç | Nasıl denetlendi |
|---|---|---|
| `claude-code` | Claude Code | araç sunuculara bağlandı |
| `gemini` | Gemini CLI | araç sunuculara bağlandı |
| `codex` | Codex CLI | araç sunucuları listeledi |
| `antigravity` | Antigravity (`agy`) | araç sunucuları listeledi |
| `claude-desktop` | Claude Desktop | yalnız resmî belge |
| `cursor` | Cursor | yalnız resmî belge |
| `copilot` | VS Code (Copilot) ve Copilot CLI | yalnız resmî belge |
| `vscode` | VS Code kullanıcı `mcp.json` | **deneysel** |

Denemeler macOS'ta yapıldı. Linux ve Windows için yazıldı ve CI akışında var, gerçek makinede henüz
denenmedi.

## Benzerleri

Bu alan kalabalık. skillshare, agentsync, mcp-sync, add-mcp, rulesync, ruler, cc-switch ve ToolHive daha
geniş işler yapar; kıyas [İngilizce README](README.md#other-tools-honestly) içinde. plugonce dar bir işi
hedefler: tek liste, hiçbir araç dosyasında anahtar yok, göstermeden yazmak yok, bağımlılık yok.

## Katkı

[CONTRIBUTING.md](CONTRIBUTING.md) ve [ilk katkı işleri](docs/good-first-issues.md). Türkçe yazabilirsin.

---

MIT lisansı. 42 İstanbul Yapay Zekâ Kulübü üyeleri yaptı. 42'nin, Model Context Protocol'ün ya da adı
geçen araçların resmî ürünü değildir.
