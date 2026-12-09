"""Captura de mídia pelo contexto Playwright que abriu a conversa."""

from __future__ import annotations

import base64
import re
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError

from ai.transcricao import LIMITE_AUDIO_BYTES

# Usa elementos HTML e nomes acessíveis, sem depender de classes do Messenger.
ROTULO_AUDIO = re.compile(
    r"^(?:(?:reproduzir|tocar|pausar|play|pause)\s+"
    r"(?:(?:a|o|this)\s+)?)?(?:mensagem de (?:áudio|audio|voz)|"
    r"(?:áudio|audio)(?: clip| message)?|voice (?:clip|message|recording))"
    r"(?:\s*[,·:–-]?\s*\d{1,2}:\d{2})?$",
    re.IGNORECASE,
)
CONTROLE_REPRODUCAO = re.compile(
    r"^(?:reproduzir|tocar|play)(?:\s+.*)?$", re.IGNORECASE,
)
ROTULO_TRILHA_AUDIO = re.compile(r"\b(?:[áa]udio|voice)\b", re.IGNORECASE)

LEITURA_LINHA = """(linha) => {
    const id = linha.closest('[data-message-id]')?.getAttribute('data-message-id')
        || linha.closest('[id^="mid."]')?.id || null;
    const controles = [...linha.querySelectorAll('button, [role="button"]')]
        .filter(el => el.getClientRects().length && !el.closest('blockquote'))
        .map(el => el.getAttribute('aria-label') || el.title || el.innerText.trim());
    return {
        aria: linha.getAttribute('aria-label'),
        id,
        nativo: [...linha.querySelectorAll('audio')].some(el => !el.closest('blockquote')),
        trilhas: [...linha.querySelectorAll('[role="slider"][aria-label]')]
            .filter(el => !el.closest('blockquote'))
            .map(el => el.getAttribute('aria-label')),
        controles,
    };
}"""
LER_FONTES = """linha => [...new Set([...linha.querySelectorAll('audio')]
    .filter(el => !el.closest('blockquote'))
    .flatMap(el => [el.currentSrc, el.src, ...[...el.querySelectorAll('source')]
        .map(source => source.src)])
    .filter(Boolean))]"""
BUSCAR_NA_PAGINA = """async ({url, limite}) => {
    const abortador = new AbortController();
    const timer = setTimeout(() => abortador.abort(), 6000);
    let leitor;
    try {
        const resp = await fetch(url, {
            credentials: 'include', redirect: 'error', signal: abortador.signal
        });
        if (resp.status !== 200 || !resp.body ||
                resp.headers.get('content-type')?.startsWith('text/html')) return null;
        leitor = resp.body.getReader();
        let tamanho = 0;
        const pedacos = [];
        while (true) {
            const {value, done} = await leitor.read();
            if (done) break;
            tamanho += value.length;
            if (tamanho > limite) return null;
            for (let inicio = 0; inicio < value.length; inicio += 16384) {
                pedacos.push(String.fromCharCode(...value.subarray(inicio, inicio + 16384)));
            }
        }
        return tamanho ? btoa(pedacos.join('')) : null;
    } catch {
        return null;
    } finally {
        clearTimeout(timer);
        abortador.abort();
    }
}"""


class CapturaAudioError(ValueError):
    """O clipe não pôde ser recuperado pelo navegador."""


def _url_meta(url: str) -> bool:
    partes = urlsplit(url)
    host = partes.hostname or ""
    return partes.scheme == "https" and not partes.username and not partes.password and any(
        host == dominio or host.endswith("." + dominio)
        for dominio in ("facebook.com", "messenger.com", "fbcdn.net", "fbsbx.com")
    )


def _baixar_fonte(pagina, url: str) -> bytes | None:
    meta = _url_meta(url)
    if not meta and not url.startswith("blob:"):
        return None
    dados = pagina.evaluate(BUSCAR_NA_PAGINA, {"url": url, "limite": LIMITE_AUDIO_BYTES})
    if dados:
        return base64.b64decode(dados)
    if not meta:
        return None

    # O fetch da página pode falhar por CORS. O request do contexto compartilha
    # os cookies do navegador e consegue buscar a mesma URL autenticada.
    resposta = pagina.context.request.get(
        url, headers={"Range": f"bytes=0-{LIMITE_AUDIO_BYTES - 1}"},
        max_redirects=0, timeout=6000,
    )
    try:
        if resposta.headers.get("content-type", "").startswith("text/html"):
            return None
        if resposta.status == 206:
            intervalo = re.fullmatch(r"bytes 0-(\d+)/(\d+)", resposta.headers.get("content-range", ""))
            if not intervalo or int(intervalo[1]) + 1 != int(intervalo[2]):
                return None
            tamanho = int(intervalo[2])
        elif resposta.status == 200:
            cabecalho = resposta.headers.get("content-length", "")
            tamanho = int(cabecalho) if cabecalho.isdecimal() else 0
        else:
            return None
        if 0 < tamanho <= LIMITE_AUDIO_BYTES:
            dados = resposta.body()
            if len(dados) == tamanho:
                return dados
    finally:
        resposta.dispose()
    return None


def capturar_audio(pagina, linha, controles: list[str]) -> bytes:
    """Recupera a mídia da linha ou observa o carregamento do player daquela linha."""
    fontes_tentadas = set()

    def buscar(fontes):
        for url in fontes:
            if url in fontes_tentadas:
                continue
            fontes_tentadas.add(url)
            try:
                dados = _baixar_fonte(pagina, url)
            except (ValueError, PlaywrightError):
                continue
            if dados:
                return dados
        return None

    try:
        dados = buscar(linha.evaluate(LER_FONTES))
        if dados:
            return dados

        botoes = [nome for nome in controles if CONTROLE_REPRODUCAO.fullmatch(nome)]
        if len(botoes) != 1:
            raise CapturaAudioError("Controle de reprodução indisponível ou ambíguo.")

        def observar(resposta):
            if not _url_meta(resposta.url) or resposta.status not in (200, 206):
                return
            mime = resposta.headers.get("content-type", "")
            if mime.startswith("audio/") or (
                resposta.request.resource_type == "media"
                and "audioclip" in urlsplit(resposta.url).path.casefold()
            ):
                respostas.add(resposta.url)

        respostas = set()
        pagina.on("response", observar)
        sonda = None
        try:
            # Alguns players criam o <audio> fora da linha. Observe somente
            # o início de uma nova reprodução durante o clique selecionado.
            sonda = pagina.evaluate_handle("""() => {
                const audios = new Map();
                const original = HTMLMediaElement.prototype.play;
                function observarPlay(...args) {
                    if (this instanceof HTMLAudioElement && !audios.has(this)) {
                        audios.set(this, this.muted);
                        this.muted = true;
                    }
                    return original.apply(this, args);
                }
                HTMLMediaElement.prototype.play = observarPlay;
                return {audios, remover() {
                    if (HTMLMediaElement.prototype.play === observarPlay) {
                        HTMLMediaElement.prototype.play = original;
                    }
                    for (const [audio, mudo] of audios) {
                        if (audios.size === 1) audio.pause();
                        audio.muted = mudo;
                    }
                }};
            }""")
            botao = linha.evaluate_handle("""(linha, nome) => [
                ...linha.querySelectorAll('button, [role="button"]')
            ].find(el => el.getClientRects().length && !el.closest('blockquote') &&
                (el.getAttribute('aria-label') || el.title || el.innerText.trim()) === nome)
            """, botoes[0])
            try:
                elemento = botao.as_element()
                if elemento is None:
                    raise CapturaAudioError("Controle de reprodução desapareceu.")
                elemento.click(timeout=3000)
            finally:
                botao.dispose()
            fontes = []
            for _ in range(12):
                pagina.wait_for_timeout(250)
                fontes = linha.evaluate(LER_FONTES) or sonda.evaluate(
                    "({audios}) => audios.size === 1 ? [...audios.keys()].map(el => el.currentSrc || el.src).filter(Boolean) : []"
                )
                dados = buscar(fontes)
                if dados:
                    return dados
            if len(respostas) == 1 and (
                not fontes or all(fonte.startswith("blob:") for fonte in fontes)
            ):
                dados = buscar(respostas)
                if dados:
                    return dados
        finally:
            pagina.remove_listener("response", observar)
            if sonda is not None:
                try:
                    sonda.evaluate("sonda => sonda.remover()")
                finally:
                    sonda.dispose()
    except PlaywrightError:
        raise CapturaAudioError("O navegador não conseguiu recuperar o áudio.") from None

    raise CapturaAudioError("O player não disponibilizou um arquivo de áudio completo.")
