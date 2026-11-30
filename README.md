# NexoDesk

Acesso remoto ao seu PC de casa pelo navegador, de qualquer lugar.

```
 PC do trabalho (navegador)  ──►  Servidor (internet)  ◄──  PC de casa (agente)
```

Os dois lados se conectam **ao servidor**, então não é preciso abrir portas no roteador de casa nem instalar nada no PC do trabalho.

| Parte | Onde roda | O que faz |
|---|---|---|
| `servidor/` | Internet (ex.: Render) | Liga os dois lados, confere a senha e entrega a página de acesso |
| `agente/` | PC de casa (Windows) | Transmite a tela e executa mouse/teclado |
| `servidor/static/index.html` | Navegador do trabalho | Tela, mouse e teclado remotos |

---

## 1. Publicar o servidor (Render, grátis)

1. Suba esta pasta para um repositório no GitHub.
2. No Render: **New → Blueprint** e escolha o repositório (ele lê o `render.yaml`).
3. Quando pedir, defina `NEXODESK_SENHA` com uma senha forte (mínimo 8 caracteres; use 16+).
4. Anote o endereço gerado, ex.: `https://nexodesk-xxxx.onrender.com`.

> Para testar sem internet: `cd servidor`, `pip install -r requirements.txt`, defina `NEXODESK_SENHA` e rode `python servidor.py`. Acesse `http://localhost:8080`.

## 2. Instalar o agente no PC de casa

1. Instale o [Python 3.11+](https://www.python.org/downloads/) marcando **"Add Python to PATH"**.
2. Copie a pasta `agente` para o PC.
3. Rode `instalar.bat`.
4. Copie `config.exemplo.json` para `config.json` e preencha:
   ```json
   {
     "servidor": "wss://nexodesk-xxxx.onrender.com",
     "senha": "a mesma senha do servidor"
   }
   ```
   (Atenção: `wss://`, não `https://`.)
5. Rode `iniciar_agente.bat`. Deve aparecer **"Conectado ao servidor"**.

**Opcional:**
- `gerar_exe.bat` cria um `NexoDesk.exe`, que não precisa de Python.
- Para iniciar junto com o Windows, aperte `Win + R`, digite `shell:startup` e coloque ali um atalho para o `iniciar_agente.bat` (ou para o `.exe`).

## 3. Acessar do trabalho

Abra o endereço do servidor no navegador, digite a senha e pronto.
Clique na tela para o teclado funcionar. A barra superior tem qualidade, tela cheia e desconectar.

---

## Segurança

- Todo o tráfego passa por HTTPS/WSS (criptografado).
- 5 senhas erradas bloqueiam aquele IP por 15 minutos.
- Só um visualizador por vez: se outro entrar, o anterior é desconectado.
- **A janela do agente fica sempre visível.** Enquanto ela estiver aberta, o PC pode ser acessado. Feche-a para bloquear.
- Nunca coloque o `config.json` no GitHub (ele já está no `.gitignore`).

## Limitações desta versão

- Só a tela principal (sem escolher monitor).
- `Ctrl+Alt+Del` e alguns atalhos do navegador (como `Ctrl+W`) não chegam ao PC remoto.
- Não funciona na tela de bloqueio do Windows nem em janelas de administrador (UAC). Deixe o PC desbloqueado ou com login automático.
- Sem áudio, sem transferência de arquivos e sem área de transferência compartilhada (ainda).
- No plano grátis do Render, o servidor "dorme" sem uso e pode levar ~1 minuto para acordar.

## Como funciona (resumo técnico)

- O agente captura a tela com `mss`, comprime em JPEG (`Pillow`) e envia via WebSocket.
- Só envia quadro novo quando a tela muda, e espera o navegador confirmar (`ack`) que desenhou antes de mandar o próximo. Isso evita atraso acumulado em internet lenta.
- O navegador envia mouse em coordenadas relativas (0–1), e o agente converte para pixels da tela.
- Mouse e teclado no PC são simulados com `pynput`.
