# Transcritor de Atas (Windows)

Grava ou transcreve reuniões no próprio computador e redige a ata. A ata é salva em Word
e, se você quiser, enviada por e-mail.

Versão para Windows do [transcriber](https://github.com/alexandre-amaral/transcriber), de
Alexandre Amaral, com geração de ata, envio por e-mail e instalação guiada.

## Instalar

1. Baixe o programa: no GitHub, botão verde **Code › Download ZIP**.
2. Extraia o ZIP numa pasta sua, por exemplo `Documentos\transcritor-atas`.
   Antes de extrair: botão direito no ZIP › **Propriedades** › marque **Desbloquear** (se aparecer).
3. Dê dois cliques em **`instalar.bat`**. Se o Windows avisar "O Windows protegeu o computador":
   **Mais informações › Executar assim mesmo**.
4. O instalador:
   - descobre sozinho se a rede usa proxy e pede o usuário e a senha da rede, se precisar;
   - instala os componentes;
   - baixa os modelos de transcrição (~2 GB);
   - cria o atalho **Transcritor de Atas** na área de trabalho.
5. No fim o programa abre na tela de **Configurações**. Cole a chave do Gemini, escolha se quer
   receber as atas por e-mail e clique em **Salvar**.

Depois disso, é só usar o atalho da área de trabalho.

### Chave do Gemini (para redigir a ata)

Abra https://aistudio.google.com/apikey, clique em **Criar chave de API** e cole a chave em
Configurações. Sem a chave o programa transcreve normalmente, mas não redige a ata.

> O texto da reunião é enviado ao Gemini para redigir a ata. Para reuniões sigilosas, use
> um modelo local (Ollama) em Configurações › Redação da ata.

## Usar

1. **Transcrição**
   - **Ao vivo:** grava o som do PC (Teams, Meet, Zoom), o microfone ou os dois.
   - **Arquivo:** áudio ou vídeo já gravado.
   - **YouTube:** pelo link do vídeo.
2. **Dados da reunião:** título, participantes e pauta. São opcionais, mas melhoram a ata.
3. **Gerar ata:** a ata aparece dividida em seções, e você pode editar tudo antes de salvar.
4. **Salvar:** grava o Word e a transcrição na pasta `atas`.
   - Se o e-mail estiver configurado, o programa tenta enviar também.
   - Se o envio não der certo (por exemplo, a rede bloqueia), aparece um aviso amarelo e a ata continua salva.

No modo ao vivo, ao parar a gravação, use **Refinar com modelo preciso** para melhorar a
transcrição (nomes, siglas). A gravação fica guardada em `atas\gravacoes`.

## Modelo de ata

Cabeçalho (órgão, unidade e subunidade, configuráveis) e identificação (assunto, data, horário,
local, coordenação), seguidos de:

1. Participantes
2. Pauta
3. Resumo
4. Relato da discussão (por item)
5. Deliberações
6. Encaminhamentos (ação × responsável × prazo)
7. Pendências e pontos em aberto
8. Próxima reunião

Termina com o fecho ("Nada mais havendo a tratar…"), a data por extenso e a assinatura de quem redigiu.

As regras de redação ficam em `prompts\ata.txt`: texto formal, sem inventar prazos nem decisões.
Edite esse arquivo para mudar o estilo.

## E-mail

Em Configurações › E-mail:

- **Só salvar na pasta:** padrão.
- **Outlook do PC:** precisa do Outlook clássico (com menu Arquivo) instalado e logado.
- **Gmail / SMTP:** conta e [senha de app](https://myaccount.google.com/apppasswords).
  Redes corporativas costumam bloquear esse envio; nesse caso a ata fica só salva.

## Problemas comuns

| O que aparece | O que fazer |
|---|---|
| Erro 407 | Usuário/senha da rede recusados. Em Configurações › Rede, tente `DOMINIO\usuario` e clique em Testar conexão. |
| Etiqueta do modelo vermelha | Os modelos não baixaram. Rode `baixar_modelos.bat` (de preferência no roteador do celular). |
| Ao vivo não capta o som do PC | O programa grava a saída de som padrão do Windows. Confira no ícone de som da barra de tarefas. |
| Erro 503 do Gemini | Google sobrecarregado. O programa já tenta de novo e usa um modelo reserva; espere uns minutos. |

## Para quem mantém

```
server.py            servidor (transcrição, ao vivo, ata, e-mail, configurações)
instalar.py          instalação guiada (rede, pacotes, modelos, atalho)
baixar_modelos.py    download dos modelos do Whisper
core/transcribe.py   faster-whisper
core/capture.py      captura WASAPI (som do PC e microfone)
core/ata.py          chamada ao modelo de linguagem, Word e HTML da ata
core/emailer.py      Outlook (COM) e SMTP
core/rede.py         detecção de proxy (registro, .pac, wpad) e testes de conexão
core/config.py       config.ini
prompts/ata.txt      instruções de redação da ata
static/              interface (index.html e config.html)
```

A configuração de cada pessoa fica em `config.ini`, que não vai para o Git, assim como a pasta `atas` e os modelos.

## Licença

MIT, como o projeto original.
