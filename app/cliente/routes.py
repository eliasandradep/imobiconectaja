import os, uuid, json
from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash, session, current_app
from ..models import db, Imobiliaria, Pessoa, TelefonePessoa, Imovel, TipoImovel, Foto

cliente_bp = Blueprint('cliente', __name__)


def _imobiliaria_ou_404():
    """
    Resolve a imobiliária pelo contexto (domínio/subdomínio ou slug na sessão).
    O portal de cadastro pelo proprietário só existe nos planos com chatbot.
    """
    from flask import g, abort
    from ..planos import plano_permite
    imob = getattr(g, 'imobiliaria', None)
    if not imob or not plano_permite(imob, 'chatbot'):
        abort(404)
    return imob


def _validar_cpf(cpf: str) -> str | None:
    """Retorna CPF limpo (só dígitos) se válido, None caso contrário."""
    try:
        from validate_docbr import CPF
        c = CPF()
        limpo = ''.join(filter(str.isdigit, cpf))
        return limpo if c.validate(limpo) else None
    except Exception:
        return None


def _extrair_imovel_ia(texto: str, imob_id: int) -> dict:
    """
    Chama a Claude API e retorna JSON com os dados do imóvel extraídos do texto.
    Usa a chave Anthropic da imobiliária; sem ela, usa a da plataforma e consome
    1 crédito de IA do plano (ver app/planos.py).
    """
    import anthropic
    from ..planos import chave_ia, consumir_credito_ia

    imob = Imobiliaria.query.get(imob_id)
    api_key, consome_credito = chave_ia(imob)
    if not api_key:
        return {"erro": consome_credito}

    client = anthropic.Anthropic(api_key=api_key)

    tipos = TipoImovel.query.filter_by(imobiliaria_id=imob_id).all()
    lista_tipos = ', '.join(t.nome for t in tipos) if tipos else 'Casa, Apartamento, Terreno, Sala Comercial'

    ferramenta = {
        "name": "cadastrar_imovel",
        "description": "Extrai dados estruturados de um imóvel a partir de descrição em texto livre.",
        "input_schema": {
            "type": "object",
            "properties": {
                "finalidade":     {"type": "string", "enum": ["Venda", "Locação", "Venda e Locação"], "description": "Finalidade do imóvel"},
                "tipo":           {"type": "string", "description": f"Tipo do imóvel. Opções: {lista_tipos}"},
                "titulo":         {"type": "string", "description": "Título curto e descritivo para o anúncio"},
                "logradouro":     {"type": "string", "description": "Rua/Avenida, se mencionada"},
                "bairro":         {"type": "string", "description": "Bairro, se mencionado"},
                "cidade":         {"type": "string", "description": "Cidade do imóvel"},
                "estado":         {"type": "string", "description": "UF com 2 letras, ex: SP"},
                "cep":            {"type": "string", "description": "CEP, se mencionado"},
                "area_construida":{"type": "number", "description": "Área construída em m²"},
                "area_terreno":   {"type": "number", "description": "Área do terreno em m²"},
                "quartos":        {"type": "integer", "description": "Número de quartos"},
                "suites":         {"type": "integer", "description": "Número de suítes"},
                "banheiros":      {"type": "integer", "description": "Número de banheiros"},
                "vagas":          {"type": "integer", "description": "Vagas de garagem"},
                "preco":          {"type": "number", "description": "Preço em R$, se mencionado"},
                "aceita_permuta": {"type": "boolean", "description": "true se o proprietário aceita permuta/troca (só para venda)"},
                "permuta_obs":    {"type": "string", "description": "O que aceita na permuta, se mencionado (ex: carro, apartamento menor)"},
                "descricao":      {"type": "string", "description": "Resumo descritivo do imóvel para o anúncio"},
                "caracteristicas":{"type": "array", "items": {"type": "string"},
                                   "description": "Lista de características extras (closet, piscina, churrasqueira etc.)"},
                "suspeito":       {"type": "boolean",
                                   "description": "true se o texto não parece um anúncio real de imóvel: brincadeira, "
                                                  "texto sem sentido, ofensivo, propaganda de outra coisa ou dados "
                                                  "incoerentes (ex: mansão de 10 suítes por R$ 5 mil)"},
                "motivo_suspeita":{"type": "string", "description": "Se suspeito, o motivo em uma frase curta"},
            },
            "required": ["finalidade", "tipo", "titulo", "cidade"],
        },
    }

    try:
        resposta = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=1024,
            tools=[ferramenta],
            messages=[{
                "role": "user",
                "content": (
                    "Você é um assistente especializado em imóveis brasileiros. "
                    "Analise a descrição abaixo e extraia todos os dados do imóvel. "
                    "Ela foi enviada por alguém que diz ser o proprietário: avalie também se "
                    "parece um anúncio real (campo 'suspeito').\n\n"
                    f"Descrição: {texto}"
                ),
            }],
            tool_choice={"type": "any"},
        )
    except Exception as e:
        current_app.logger.error(f'Erro na extração por IA (imobiliária {imob_id}): {e}')
        return {"erro": "Não foi possível analisar a descrição agora. Tente novamente."}

    if consome_credito:
        consumir_credito_ia(imob)

    for bloco in resposta.content:
        if bloco.type == "tool_use" and bloco.name == "cadastrar_imovel":
            return bloco.input

    return {}


def _num(v):
    """Converte número vindo da IA ou de formulário (aceita '550.000,00', '550000', 120.5)."""
    if v in (None, ''):
        return 0
    if isinstance(v, (int, float)):
        return float(v)
    s = ''.join(c for c in str(v) if c.isdigit() or c in ',.')
    if ',' in s:                       # formato brasileiro: ponto = milhar, vírgula = decimal
        s = s.replace('.', '').replace(',', '.')
    elif s.count('.') > 1 or (s.count('.') == 1 and len(s.split('.')[1]) == 3):
        s = s.replace('.', '')         # '550.000' / '1.250.000' → separador de milhar
    try:
        return float(s) if s else 0
    except ValueError:
        return 0


def _sim(v):
    """Booleano vindo de JSON (True) ou de formulário ('on', '1', 'sim')."""
    return v is True or str(v).strip().lower() in ('on', '1', 'true', 'sim', 's')


def criar_imovel_proprietario(imob, pessoa_id, dados, origem, alertas_extra=None):
    """
    Cria o imóvel enviado pelo próprio proprietário (WhatsApp ou portal).
    Entra como 'pendente': só aparece no site depois que o corretor aprova, com os
    alertas antifraude (IA, preço, CEP...) para o corretor revisar.
    `dados` usa os nomes da extração por IA (area_construida, area_terreno...).
    Retorna o Imovel (sem commit) ou None se a imobiliária não tem tipos cadastrados.
    """
    from ..antifraude import alertas_conteudo, limpar_expirados
    limpar_expirados(imob.id)
    tipos = TipoImovel.query.filter_by(imobiliaria_id=imob.id).all()
    nome_tipo = (dados.get('tipo') or '').strip().lower()
    tipo = next((t for t in tipos if t.nome.lower() == nome_tipo), None) or (tipos[0] if tipos else None)
    if not tipo:
        return None

    finalidade = dados.get('finalidade')
    if finalidade not in ('Venda', 'Locação', 'Venda e Locação'):
        finalidade = 'Venda'

    ultimo = Imovel.query.filter_by(imobiliaria_id=imob.id).order_by(Imovel.id.desc()).first()
    codigo_ref = f"{tipo.prefixo}{((ultimo.id + 1) if ultimo else 1):04d}"

    imovel = Imovel(
        imobiliaria_id=imob.id,
        tipo_id=tipo.id,
        codigo_ref=codigo_ref,
        titulo=(dados.get('titulo') or f'{tipo.nome} para {finalidade}')[:200],
        finalidade=finalidade,
        cidade=(dados.get('cidade') or '')[:100],
        estado=(dados.get('estado') or '')[:2].upper(),
        bairro=(dados.get('bairro') or '')[:100],
        logradouro=(dados.get('logradouro') or '')[:200],
        cep=(dados.get('cep') or '')[:10],
        quartos=int(_num(dados.get('quartos'))),
        suites=int(_num(dados.get('suites'))),
        banheiros=int(_num(dados.get('banheiros'))),
        vagas=int(_num(dados.get('vagas'))),
        area_util=_num(dados.get('area_construida')),
        area_total=_num(dados.get('area_terreno')) or _num(dados.get('area_construida')),
        preco=_num(dados.get('preco')),
        descricao=dados.get('descricao') or '',
        proprietario_id=pessoa_id,
        status_publicacao='pendente',
        origem_cadastro=origem,
        aceita_permuta=_sim(dados.get('aceita_permuta')) and finalidade != 'Locação',
        permuta_obs=((dados.get('permuta_obs') or '').strip()[:300] or None) if finalidade != 'Locação' else None,
    )
    alertas = list(alertas_extra or []) + alertas_conteudo(dados, finalidade)
    imovel.alerta_moderacao = '\n'.join(alertas) or None
    db.session.add(imovel)
    return imovel


def obter_ou_criar_proprietario(imob, cpf, nome, telefone, email=None, pessoa_id=None):
    """
    Proprietário do anúncio. A pessoa só é criada aqui, quando o imóvel é confirmado,
    para que cadastros abandonados não deixem registros na base.
    """
    if pessoa_id:
        return Pessoa.query.filter_by(id=pessoa_id, imobiliaria_id=imob.id).first()
    pessoa = Pessoa.query.filter_by(imobiliaria_id=imob.id, documento=cpf).first()
    if pessoa:
        return pessoa
    pessoa = Pessoa(imobiliaria_id=imob.id, nome=nome, documento=cpf,
                    email=email or None, tipo='Proprietário')
    db.session.add(pessoa)
    db.session.flush()
    if telefone:
        db.session.add(TelefonePessoa(pessoa_id=pessoa.id, numero=telefone))
    return pessoa


def salvar_foto_proprietario(imob, imovel, conteudo: bytes):
    """
    Valida e grava uma foto enviada pelo proprietário. Foto repetida de outro anúncio
    da imobiliária vira alerta para o corretor. Retorna (ok, motivo_recusa).
    """
    from ..antifraude import analisar_foto, foto_repetida, adicionar_alerta
    ok, motivo, phash, ext = analisar_foto(conteudo)
    if not ok:
        return False, motivo
    pasta = os.path.join(current_app.root_path, 'static', 'uploads', str(imob.id), 'imoveis', str(imovel.id))
    os.makedirs(pasta, exist_ok=True)
    nome = f'{uuid.uuid4().hex}.{ext}'
    with open(os.path.join(pasta, nome), 'wb') as f:
        f.write(conteudo)
    ja_tem = Foto.query.filter_by(imovel_id=imovel.id).count() > 0
    db.session.add(Foto(imovel_id=imovel.id, url=f'uploads/{imob.id}/imoveis/{imovel.id}/{nome}',
                        principal=not ja_tem, phash=phash))
    repetida = foto_repetida(imob.id, phash, imovel.id)
    if repetida:
        adicionar_alerta(imovel, f'Foto igual à de outro anúncio ({repetida})')
    return True, None


def nome_valido(nome):
    """Nome e sobrenome, só letras."""
    import re
    partes = [p for p in (nome or '').split() if p]
    return (len(partes) >= 2 and len(nome.strip()) <= 150
            and all(re.fullmatch(r"[A-Za-zÀ-ÿ'.-]+", p) for p in partes))


# ── ROTAS ─────────────────────────────────────────────────────────────────────
#
# Fluxo do portal (estado na sessão, prefixo cl_):
#   /cliente            CPF + WhatsApp + aceite do termo (+ CAPTCHA, se configurado)
#   /cliente/verificar  código enviado ao WhatsApp (quando a imobiliária tem Evolution)
#   /cliente/cadastro   nome e e-mail (só CPF novo; a Pessoa ainda não é criada)
#   /cliente/anunciar   dados + fotos → cria proprietário e imóvel pendente

_SESSAO = ('cl_imob', 'cl_cpf', 'cl_tel', 'cl_pessoa_id', 'cl_novo',
           'cl_otp', 'cl_otp_requerido', 'cl_verificado')


def _limpar_sessao():
    for k in _SESSAO:
        session.pop(k, None)


def _ip():
    """IP do visitante. Atrás do proxy do Railway, o último X-Forwarded-For é o adicionado pelo proxy."""
    xff = request.headers.get('X-Forwarded-For', '')
    return (xff.split(',')[-1].strip() if xff else request.remote_addr) or 'desconhecido'


def _captcha_ok():
    """Cloudflare Turnstile. Sem chaves configuradas, não exige CAPTCHA."""
    segredo = current_app.config.get('TURNSTILE_SECRET_KEY')
    if not segredo:
        return True
    import requests as req
    try:
        r = req.post('https://challenges.cloudflare.com/turnstile/v0/siteverify', timeout=8, data={
            'secret': segredo, 'response': request.form.get('cf-turnstile-response', ''), 'remoteip': _ip()})
        return bool(r.json().get('success'))
    except Exception:
        current_app.logger.warning('Turnstile indisponível; seguindo sem CAPTCHA.')
        return True


def _hash_codigo(codigo):
    import hashlib, hmac
    return hmac.new(current_app.config['SECRET_KEY'].encode(), codigo.encode(), hashlib.sha256).hexdigest()


def _enviar_codigo(imob):
    """Envia o código de 6 dígitos ao WhatsApp informado. Retorna mensagem de erro ou None."""
    import secrets, time
    from ..antifraude import contar, registrar, numero_whatsapp, MAX_CODIGOS_HORA
    from ..whatsapp.routes import _enviar
    tel = session['cl_tel']
    if contar(imob.id, 'otp_envio', 1, telefone=tel) >= MAX_CODIGOS_HORA:
        return 'Muitos códigos enviados para este número. Tente novamente em uma hora.'
    codigo = f'{secrets.randbelow(10**6):06d}'
    session['cl_otp'] = {'h': _hash_codigo(codigo), 'exp': time.time() + 600, 'tent': 0}
    registrar(imob.id, 'otp_envio', telefone=tel)
    _enviar(numero_whatsapp(tel),
            f'Seu código de verificação da *{imob.nome}* é: *{codigo}*\n\n'
            'Ele vale por 10 minutos. Se você não pediu este código, ignore esta mensagem.', imob)
    return None


def _sessao_valida(imob):
    """Identificação concluída nesta imobiliária (e código confirmado, quando exigido)."""
    return bool(session.get('cl_imob') == imob.id and session.get('cl_cpf') and session.get('cl_tel')
                and (session.get('cl_verificado') or not session.get('cl_otp_requerido')))


def _proximo_passo():
    return redirect(url_for('cliente.anunciar') if session.get('cl_pessoa_id')
                    else url_for('cliente.cadastro'))


@cliente_bp.route('/<slug>/cliente')
def portal_por_slug(slug):
    """Acesso pelo host da plataforma: /{slug}/cliente → grava a imobiliária na sessão."""
    from flask import abort
    imob = Imobiliaria.query.filter_by(slug=slug, ativo=True).first()
    if not imob:
        abort(404)
    session['_site_imob_id'] = imob.id
    return redirect(url_for('cliente.portal'))


@cliente_bp.route('/cliente')
def portal():
    imob = _imobiliaria_ou_404()
    return render_template('cliente/portal.html', imob=imob,
                           turnstile_key=current_app.config.get('TURNSTILE_SITE_KEY'))


@cliente_bp.route('/cliente/identificar', methods=['POST'])
def identificar():
    from ..antifraude import (bloqueado, registrar_cpf_recusado, telefone_confere,
                              chave_telefone, MSG_BLOQUEADO)
    from ..whatsapp.routes import _evolution
    imob = _imobiliaria_ou_404()
    _limpar_sessao()
    ip  = _ip()
    tel = request.form.get('telefone', '').strip()

    def erro(msg):
        flash(msg, 'danger')
        return redirect(url_for('cliente.portal'))

    if not request.form.get('aceite'):
        return erro('Para continuar, confirme a declaração de que você é o proprietário ou representante.')
    if not _captcha_ok():
        return erro('Não foi possível confirmar que você não é um robô. Tente novamente.')
    if bloqueado(imob.id, telefone=tel, ip=ip):
        return erro(MSG_BLOQUEADO)
    if len(chave_telefone(tel) or '') != 10:
        return erro('Informe um número de WhatsApp válido, com DDD.')

    cpf = _validar_cpf(request.form.get('cpf', ''))
    if not cpf:
        bloqueou = registrar_cpf_recusado(imob.id, telefone=tel, ip=ip)
        return erro(MSG_BLOQUEADO if bloqueou else 'CPF inválido. Verifique e tente novamente.')
    if bloqueado(imob.id, cpf=cpf):
        return erro(MSG_BLOQUEADO)

    pessoa = Pessoa.query.filter_by(imobiliaria_id=imob.id, documento=cpf).first()
    if pessoa and not telefone_confere(pessoa, tel):
        # Não revela o nome do titular: o CPF pode não ser de quem está digitando
        bloqueou = registrar_cpf_recusado(imob.id, telefone=tel, ip=ip)
        return erro(MSG_BLOQUEADO if bloqueou else
                    'Não foi possível validar este CPF com o WhatsApp informado. '
                    'Se o CPF é seu, fale com a imobiliária para atualizar seu cadastro.')

    session.update(cl_imob=imob.id, cl_cpf=cpf, cl_tel=tel,
                   cl_pessoa_id=pessoa.id if pessoa else None,
                   cl_otp_requerido=bool(_evolution(imob)), cl_verificado=False)

    if session['cl_otp_requerido']:
        msg = _enviar_codigo(imob)
        if msg:
            _limpar_sessao()
            return erro(msg)
        return redirect(url_for('cliente.verificar'))
    return _proximo_passo()


@cliente_bp.route('/cliente/verificar', methods=['GET', 'POST'])
def verificar():
    import hmac, time
    from ..antifraude import registrar, MAX_FALHAS_CODIGO
    imob = _imobiliaria_ou_404()
    otp = session.get('cl_otp')
    if session.get('cl_imob') != imob.id or not otp:
        return redirect(url_for('cliente.portal'))

    if request.method == 'POST':
        if request.form.get('reenviar'):
            msg = _enviar_codigo(imob)
            flash(msg or 'Enviamos um novo código para o seu WhatsApp.', 'danger' if msg else 'success')
            return redirect(url_for('cliente.verificar'))

        codigo = ''.join(filter(str.isdigit, request.form.get('codigo', '')))
        if time.time() > otp['exp']:
            flash('O código expirou. Peça um novo código.', 'danger')
        elif hmac.compare_digest(_hash_codigo(codigo), otp['h']):
            session['cl_verificado'] = True
            session.pop('cl_otp', None)
            return _proximo_passo()
        else:
            otp['tent'] += 1
            session['cl_otp'] = otp
            registrar(imob.id, 'otp_falha', telefone=session['cl_tel'], ip=_ip())
            if otp['tent'] >= MAX_FALHAS_CODIGO:
                _limpar_sessao()
                flash('Código incorreto muitas vezes. Comece novamente.', 'danger')
                return redirect(url_for('cliente.portal'))
            flash('Código incorreto. Confira a mensagem no seu WhatsApp.', 'danger')

    tel = ''.join(filter(str.isdigit, session['cl_tel']))
    return render_template('cliente/verificar.html', imob=imob, tel_final=tel[-4:])


@cliente_bp.route('/cliente/cadastro', methods=['GET', 'POST'])
def cadastro():
    imob = _imobiliaria_ou_404()
    if not _sessao_valida(imob):
        return redirect(url_for('cliente.portal'))
    if session.get('cl_pessoa_id'):
        return redirect(url_for('cliente.anunciar'))
    cpf = session['cl_cpf']

    if request.method == 'POST':
        nome  = ' '.join(request.form.get('nome', '').split()).title()
        email = request.form.get('email', '').strip()
        if not nome_valido(nome):
            flash('Informe seu nome completo (nome e sobrenome, apenas letras).', 'danger')
            return render_template('cliente/cadastro.html', imob=imob, cpf=cpf)
        # A Pessoa só é criada quando o imóvel for enviado
        session['cl_novo'] = {'nome': nome, 'email': email[:120]}
        return redirect(url_for('cliente.anunciar'))

    return render_template('cliente/cadastro.html', imob=imob, cpf=cpf)


@cliente_bp.route('/cliente/anunciar', methods=['GET', 'POST'])
def anunciar():
    from ..antifraude import bloqueado, pode_cadastrar, registrar, analisar_foto, MSG_BLOQUEADO
    imob = _imobiliaria_ou_404()
    if not _sessao_valida(imob) or not (session.get('cl_pessoa_id') or session.get('cl_novo')):
        return redirect(url_for('cliente.portal'))

    tipos = TipoImovel.query.filter_by(imobiliaria_id=imob.id).all()
    cpf, tel, ip = session['cl_cpf'], session['cl_tel'], _ip()

    if request.method == 'POST':
        if bloqueado(imob.id, telefone=tel, cpf=cpf, ip=ip):
            _limpar_sessao()
            flash(MSG_BLOQUEADO, 'danger')
            return redirect(url_for('cliente.portal'))
        ok, msg = pode_cadastrar(imob.id, telefone=tel, cpf=cpf, ip=ip)
        if not ok:
            flash(msg, 'danger')
            return render_template('cliente/anunciar.html', imob=imob, tipos=tipos)

        fotos = [f.read() for f in request.files.getlist('fotos') if f and f.filename]
        if not any(analisar_foto(c)[0] for c in fotos):
            flash('Envie pelo menos 1 foto do imóvel (JPG, PNG ou WEBP, com no mínimo 300px).', 'danger')
            return render_template('cliente/anunciar.html', imob=imob, tipos=tipos)

        novo = session.get('cl_novo') or {}
        pessoa = obter_ou_criar_proprietario(imob, cpf, novo.get('nome'), tel, novo.get('email'),
                                             pessoa_id=session.get('cl_pessoa_id'))
        alertas = [] if session.get('cl_verificado') else ['WhatsApp do proprietário não confirmado por código']
        imovel = criar_imovel_proprietario(imob, pessoa.id, request.form.to_dict(),
                                           origem='Portal', alertas_extra=alertas)
        if not imovel:
            db.session.rollback()
            flash('Nenhum tipo de imóvel cadastrado. Contate a imobiliária.', 'danger')
            return redirect(url_for('cliente.anunciar'))
        db.session.flush()

        recusadas = 0
        for conteudo in fotos:
            salvo, _ = salvar_foto_proprietario(imob, imovel, conteudo)
            recusadas += not salvo

        db.session.commit()
        registrar(imob.id, 'cadastro', telefone=tel, ip=ip)
        _limpar_sessao()
        aviso = f' {recusadas} arquivo(s) não eram fotos válidas e foram ignorados.' if recusadas else ''
        flash('Imóvel enviado! A imobiliária vai analisar as informações e entrar em contato.' + aviso, 'success')
        return redirect(url_for('cliente.confirmacao'))

    return render_template('cliente/anunciar.html', imob=imob, tipos=tipos)


@cliente_bp.route('/cliente/confirmacao')
def confirmacao():
    imob = _imobiliaria_ou_404()
    return render_template('cliente/confirmacao.html', imob=imob)


# ── API: extração via IA ──────────────────────────────────────────────────────

@cliente_bp.route('/api/extrair-imovel', methods=['POST'])
def extrair_imovel():
    """Só para quem já se identificou no portal; limitado por IP (consome créditos de IA)."""
    from ..antifraude import contar, registrar
    imob = _imobiliaria_ou_404()
    if not _sessao_valida(imob):
        return jsonify({'erro': 'Identifique-se no portal antes de usar a análise automática.'}), 403
    if contar(imob.id, 'ia_portal', 1, ip=_ip()) >= 10:
        return jsonify({'erro': 'Limite de análises por hora atingido. Preencha os campos manualmente.'}), 429

    dados = request.get_json(silent=True) or {}
    texto = (dados.get('texto') or '').strip()
    if not texto or len(texto) < 20:
        return jsonify({'erro': 'Descreva o imóvel com mais detalhes.'}), 400

    registrar(imob.id, 'ia_portal', ip=_ip())
    resultado = _extrair_imovel_ia(texto, imob.id)
    if 'erro' in resultado:
        return jsonify(resultado), 500
    # Os sinais de moderação ficam no servidor; o formulário não precisa deles
    resultado.pop('suspeito', None)
    resultado.pop('motivo_suspeita', None)
    return jsonify(resultado)
