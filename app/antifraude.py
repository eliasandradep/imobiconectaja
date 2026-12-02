"""
Proteções contra cadastros indevidos feitos pelo proprietário (bot de WhatsApp e portal).

Camadas (todas isoladas por imobiliária):
  - lista de bloqueio (telefone, CPF, IP), manual ou automática;
  - limites de volume (CPFs recusados, cadastros por dia, pendentes por CPF, códigos);
  - alertas de conteúdo para o corretor (IA, preço fora da faixa, CEP, foto repetida);
  - validação das fotos (imagem real, tamanho mínimo, hash perceptual);
  - limpeza automática de pendentes antigos e registros de controle.
"""
import io, os, re
from datetime import datetime, timedelta

import requests as req
from flask import current_app

from .models import (db, BloqueioCadastro, TentativaCadastro, Imovel, Foto,
                     ConversaBot, Lead)

# ── Limites ──────────────────────────────────────────────────────────────────
MAX_CPF_RECUSADOS      = 3      # CPFs recusados por telefone/IP em 24h → bloqueio temporário
HORAS_BLOQUEIO_AUTO    = 24
MAX_CADASTROS_TEL_DIA  = 5      # imóveis enviados por telefone em 24h
MAX_CADASTROS_IP_DIA   = 10     # imóveis enviados por IP (portal) em 24h
MAX_PENDENTES_CPF      = 3      # imóveis pendentes ao mesmo tempo por proprietário
MAX_CODIGOS_HORA       = 5      # códigos de verificação enviados por telefone por hora
MAX_FALHAS_CODIGO      = 5      # tentativas erradas de código
DIAS_EXPIRA_PENDENTE   = 30     # pendente não aprovado é apagado
FOTO_LADO_MINIMO       = 300    # px
PRECO_FAIXA = {                 # faixas plausíveis (R$); fora disso vira alerta
    'Locação': (200, 100_000),
    'Venda':   (10_000, 100_000_000),
}

MSG_BLOQUEADO = ('Não é possível continuar este cadastro no momento. '
                 'Se precisar, fale diretamente com a imobiliária.')


# ── Normalização ─────────────────────────────────────────────────────────────

def chave_telefone(numero):
    """
    Chave estável do telefone: DDD + 8 últimos dígitos. Ignora o 55 e o 9º dígito,
    que o WhatsApp às vezes omite.
    """
    d = re.sub(r'\D', '', str(numero or ''))
    if len(d) >= 12 and d.startswith('55'):
        d = d[2:]
    if len(d) < 10:
        return d or None
    return d[:2] + d[-8:]


def numero_whatsapp(numero):
    """Número completo para envio pelo WhatsApp (com 55)."""
    d = re.sub(r'\D', '', str(numero or ''))
    return d if d.startswith('55') and len(d) >= 12 else '55' + d


def _chaves(telefone=None, cpf=None, ip=None):
    out = []
    if telefone and chave_telefone(telefone):
        out.append(('telefone', chave_telefone(telefone)))
    if cpf:
        out.append(('cpf', re.sub(r'\D', '', cpf)))
    if ip:
        out.append(('ip', ip))
    return out


# ── Bloqueios ────────────────────────────────────────────────────────────────

def bloqueado(imob_id, telefone=None, cpf=None, ip=None):
    agora = datetime.utcnow()
    for tipo, valor in _chaves(telefone, cpf, ip):
        b = BloqueioCadastro.query.filter_by(imobiliaria_id=imob_id, tipo=tipo, valor=valor).first()
        if b and (b.expira_em is None or b.expira_em > agora):
            return b
    return None


def bloquear(imob_id, tipo, valor, motivo, horas=None):
    if not valor:
        return
    if tipo == 'telefone':
        valor = chave_telefone(valor)
    elif tipo == 'cpf':
        valor = re.sub(r'\D', '', valor)
    expira = datetime.utcnow() + timedelta(hours=horas) if horas else None
    b = BloqueioCadastro.query.filter_by(imobiliaria_id=imob_id, tipo=tipo, valor=valor).first()
    if b:
        # bloqueio permanente nunca é rebaixado para temporário
        if b.expira_em is not None:
            b.expira_em, b.motivo = expira, motivo
    else:
        db.session.add(BloqueioCadastro(imobiliaria_id=imob_id, tipo=tipo, valor=valor,
                                        motivo=motivo[:200], expira_em=expira))
    db.session.commit()


# ── Contadores ───────────────────────────────────────────────────────────────

def registrar(imob_id, evento, telefone=None, cpf=None, ip=None):
    for tipo, valor in _chaves(telefone, cpf, ip):
        db.session.add(TentativaCadastro(imobiliaria_id=imob_id, chave=f'{tipo}:{valor}', evento=evento))
    db.session.commit()


def contar(imob_id, evento, horas, telefone=None, cpf=None, ip=None):
    """Maior contagem entre as chaves informadas na janela de tempo."""
    desde = datetime.utcnow() - timedelta(hours=horas)
    maior = 0
    for tipo, valor in _chaves(telefone, cpf, ip):
        n = TentativaCadastro.query.filter(
            TentativaCadastro.imobiliaria_id == imob_id,
            TentativaCadastro.chave == f'{tipo}:{valor}',
            TentativaCadastro.evento == evento,
            TentativaCadastro.criado_em >= desde,
        ).count()
        maior = max(maior, n)
    return maior


def registrar_cpf_recusado(imob_id, telefone=None, ip=None):
    """Registra a recusa; ao atingir o limite, bloqueia telefone/IP por 24h. Retorna True se bloqueou."""
    registrar(imob_id, 'cpf_recusado', telefone=telefone, ip=ip)
    if contar(imob_id, 'cpf_recusado', 24, telefone=telefone, ip=ip) >= MAX_CPF_RECUSADOS:
        motivo = f'{MAX_CPF_RECUSADOS} CPFs recusados em 24h'
        if telefone:
            bloquear(imob_id, 'telefone', telefone, motivo, HORAS_BLOQUEIO_AUTO)
        if ip:
            bloquear(imob_id, 'ip', ip, motivo, HORAS_BLOQUEIO_AUTO)
        return True
    return False


def pode_cadastrar(imob_id, telefone=None, cpf=None, ip=None):
    """(True, None) ou (False, mensagem para o proprietário)."""
    if contar(imob_id, 'cadastro', 24, telefone=telefone) >= MAX_CADASTROS_TEL_DIA or \
            (ip and contar(imob_id, 'cadastro', 24, ip=ip) >= MAX_CADASTROS_IP_DIA):
        return False, ('Você atingiu o limite de imóveis enviados hoje. '
                       'Tente novamente amanhã ou fale com a imobiliária.')
    if cpf:
        from .models import Pessoa
        pessoa = Pessoa.query.filter_by(imobiliaria_id=imob_id, documento=re.sub(r'\D', '', cpf)).first()
        if pessoa:
            pendentes = Imovel.query.filter_by(imobiliaria_id=imob_id, proprietario_id=pessoa.id,
                                               status_publicacao='pendente').count()
            if pendentes >= MAX_PENDENTES_CPF:
                return False, ('Você já tem imóveis aguardando análise da imobiliária. '
                               'Aguarde a aprovação antes de enviar outros.')
    return True, None


# ── Telefone de um CPF já cadastrado ─────────────────────────────────────────

def telefone_confere(pessoa, telefone):
    """O telefone informado é um dos telefones cadastrados desta pessoa?"""
    chave = chave_telefone(telefone)
    return bool(chave) and any(chave_telefone(t.numero) == chave for t in pessoa.telefones)


# ── Alertas de conteúdo ──────────────────────────────────────────────────────

def alertas_conteudo(dados, finalidade):
    """Lista de alertas para o corretor, a partir dos dados do anúncio."""
    alertas = []
    if dados.get('suspeito'):
        alertas.append('IA: ' + (dados.get('motivo_suspeita') or 'conteúdo suspeito'))

    from .cliente.routes import _num
    preco = _num(dados.get('preco'))
    faixa = PRECO_FAIXA.get('Locação' if finalidade == 'Locação' else 'Venda')
    if preco and not (faixa[0] <= preco <= faixa[1]):
        alertas.append(f'Preço fora da faixa usual para {finalidade.lower()} (R$ {preco:,.0f})'.replace(',', '.'))

    alerta_cep = verificar_cep(dados.get('cep'), dados.get('cidade'))
    if alerta_cep:
        alertas.append(alerta_cep)
    return alertas


def verificar_cep(cep, cidade):
    """Confere o CEP no ViaCEP. Falha de rede não gera alerta."""
    d = re.sub(r'\D', '', str(cep or ''))
    if not d:
        return None
    if len(d) != 8:
        return f'CEP inválido ({cep})'
    try:
        r = req.get(f'https://viacep.com.br/ws/{d}/json/', timeout=4)
        info = r.json() if r.status_code == 200 else None
    except Exception:
        return None
    if info is None:
        return None
    if info.get('erro'):
        return f'CEP inexistente ({cep})'
    if cidade and _sem_acento(info.get('localidade', '')) != _sem_acento(cidade):
        return f'CEP {cep} é de {info.get("localidade")}/{info.get("uf")}, não de {cidade}'
    return None


def _sem_acento(txt):
    import unicodedata
    return ''.join(c for c in unicodedata.normalize('NFD', (txt or '').strip().lower())
                   if unicodedata.category(c) != 'Mn')


def adicionar_alerta(imovel, texto):
    atuais = [a for a in (imovel.alerta_moderacao or '').split('\n') if a]
    if texto not in atuais:
        atuais.append(texto)
    imovel.alerta_moderacao = '\n'.join(atuais) or None


# ── Fotos ────────────────────────────────────────────────────────────────────

def analisar_foto(conteudo: bytes):
    """
    Valida a imagem e calcula o hash perceptual.
    Retorna (ok, motivo_recusa, phash, extensao).
    """
    from PIL import Image
    try:
        img = Image.open(io.BytesIO(conteudo))
        img.verify()                                   # arquivo íntegro?
        img = Image.open(io.BytesIO(conteudo))
    except Exception:
        return False, 'O arquivo enviado não é uma imagem válida.', None, None
    if min(img.size) < FOTO_LADO_MINIMO:
        return False, f'Foto muito pequena (mínimo {FOTO_LADO_MINIMO}px).', None, None
    ext = {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp'}.get(img.format)
    if not ext:
        return False, 'Formato não aceito. Envie JPG, PNG ou WEBP.', None, None
    # dHash 9x8 em tons de cinza: resiste a recompressão e redimensionamento
    g = img.convert('L').resize((9, 8))
    px = list(g.getdata())
    bits = 0
    for lin in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[lin * 9 + col] > px[lin * 9 + col + 1])
    return True, None, f'{bits:016x}', ext


def foto_repetida(imob_id, phash, imovel_id, distancia_max=5):
    """Código do outro imóvel da mesma imobiliária que já usa esta foto, ou None."""
    if not phash:
        return None
    alvo = int(phash, 16)
    fotos = (db.session.query(Foto.phash, Imovel.codigo_ref)
             .join(Imovel, Foto.imovel_id == Imovel.id)
             .filter(Imovel.imobiliaria_id == imob_id, Imovel.id != imovel_id, Foto.phash.isnot(None))
             .all())
    for ph, ref in fotos:
        if bin(int(ph, 16) ^ alvo).count('1') <= distancia_max:
            return ref or 'outro anúncio'
    return None


# ── Arquivos e limpeza ───────────────────────────────────────────────────────

def remover_arquivos_imovel(imovel):
    """Apaga do disco as fotos do imóvel (os registros saem por cascade)."""
    import shutil
    base = os.path.join(current_app.root_path, 'static')
    for f in imovel.fotos:
        try:
            os.remove(os.path.join(base, f.url))
        except OSError:
            pass
    for pasta in (os.path.join(base, 'uploads', str(imovel.imobiliaria_id), str(imovel.id)),
                  os.path.join(base, 'uploads', str(imovel.imobiliaria_id), 'imoveis', str(imovel.id))):
        shutil.rmtree(pasta, ignore_errors=True)


def remover_proprietario_se_orfao(pessoa, exceto_imovel_id=None):
    """Remove a pessoa se ela não tem outros imóveis nem leads (cadastro só para o anúncio recusado)."""
    if not pessoa:
        return
    outros = Imovel.query.filter(Imovel.proprietario_id == pessoa.id,
                                 Imovel.id != exceto_imovel_id).count()
    leads = Lead.query.filter_by(pessoa_id=pessoa.id).count()
    if not outros and not leads:
        db.session.delete(pessoa)


def limpar_expirados(imob_id):
    """
    Apaga pendentes não aprovados há mais de DIAS_EXPIRA_PENDENTE dias (com fotos e o
    proprietário, se ficar órfão), contadores antigos, bloqueios vencidos e conversas paradas.
    """
    agora = datetime.utcnow()
    limite = agora - timedelta(days=DIAS_EXPIRA_PENDENTE)
    vencidos = Imovel.query.filter(Imovel.imobiliaria_id == imob_id,
                                   Imovel.status_publicacao == 'pendente',
                                   Imovel.data_cadastro < limite).all()
    for im in vencidos:
        remover_arquivos_imovel(im)
        pessoa = im.proprietario
        db.session.delete(im)
        db.session.flush()
        remover_proprietario_se_orfao(pessoa)
    TentativaCadastro.query.filter(TentativaCadastro.imobiliaria_id == imob_id,
                                   TentativaCadastro.criado_em < agora - timedelta(days=7)).delete()
    BloqueioCadastro.query.filter(BloqueioCadastro.imobiliaria_id == imob_id,
                                  BloqueioCadastro.expira_em.isnot(None),
                                  BloqueioCadastro.expira_em < agora).delete()
    ConversaBot.query.filter(ConversaBot.imobiliaria_id == imob_id,
                             ConversaBot.atualizado_em < agora - timedelta(days=7)).delete()
    db.session.commit()
    return len(vencidos)
