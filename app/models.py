from . import db
from datetime import datetime
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash


class Imobiliaria(db.Model):
    __tablename__ = 'imobiliarias'
    id         = db.Column(db.Integer, primary_key=True)
    nome       = db.Column(db.String(100), nullable=False)
    dominio    = db.Column(db.String(100), unique=True, nullable=False)
    api_token  = db.Column(db.String(100), unique=True, nullable=False)
    ativo                 = db.Column(db.Boolean, default=True)
    plano                 = db.Column(db.String(30),  default='basic')
    criado_em             = db.Column(db.DateTime,    default=datetime.utcnow)
    # Domínios
    slug                  = db.Column(db.String(80),  unique=True)   # ex: "imob-master" → imob-master.imobiconectaja.com.br
    dominio_personalizado = db.Column(db.String(255))                # ex: "www.imobiliaria.com.br"
    tema_ativo     = db.Column(db.String(50),  default='clean')
    logo_url       = db.Column(db.String(255))
    whatsapp       = db.Column(db.String(20))
    layout_banner  = db.Column(db.String(20),  default='fullscreen')
    layout_busca   = db.Column(db.String(20),  default='abaixo')
    layout_grid    = db.Column(db.String(5),   default='3')
    layout_logo    = db.Column(db.String(20),  default='esquerda')
    # Configurações gerais
    email_contato      = db.Column(db.String(120))   # recebe leads/mensagens
    email_exibicao     = db.Column(db.String(120))   # exibido no site
    telefone           = db.Column(db.String(30))    # telefone fixo no rodapé
    slogan             = db.Column(db.String(200))   # texto do rodapé/hero
    ordenacao_imoveis  = db.Column(db.String(20),  default='recentes')  # recentes|destaque|preco_asc|preco_desc
    imoveis_por_pagina = db.Column(db.Integer,     default=9)
    anthropic_api_key  = db.Column(db.String(200))
    # WhatsApp (Evolution API) — cada imobiliária tem a própria instância/número
    evolution_url      = db.Column(db.String(255))   # vazio = EVOLUTION_API_URL global
    evolution_instance = db.Column(db.String(100))   # nome da instância na Evolution
    evolution_apikey   = db.Column(db.String(200))   # apikey da instância
    webhook_token      = db.Column(db.String(64))    # identifica a imobiliária no webhook

    usuarios     = db.relationship('Usuario',    backref='imobiliaria', lazy=True)
    imoveis      = db.relationship('Imovel',     backref='imobiliaria', lazy=True)
    tipos_imovel = db.relationship('TipoImovel', backref='imobiliaria', lazy=True)
    leads        = db.relationship('Lead',       backref='imobiliaria', lazy=True)
    banners      = db.relationship('BannerSite', backref='imobiliaria', lazy=True,
                                   order_by='BannerSite.ordem')
    paginas      = db.relationship('PaginaSite', backref='imobiliaria', lazy=True,
                                   order_by='PaginaSite.ordem')
    menu_links   = db.relationship('MenuLink',   backref='imobiliaria', lazy=True,
                                   order_by='MenuLink.ordem')
    pessoas      = db.relationship('Pessoa',     backref='imobiliaria', lazy=True)


class TipoImovel(db.Model):
    __tablename__ = 'tipos_imovel'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    nome           = db.Column(db.String(50), nullable=False)
    prefixo        = db.Column(db.String(5),  nullable=False)


class Usuario(db.Model, UserMixin):
    __tablename__ = 'usuarios'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    nome           = db.Column(db.String(100), nullable=False)
    email          = db.Column(db.String(120), unique=True, nullable=False)
    senha_hash     = db.Column(db.String(256))

    def set_senha(self, senha):
        self.senha_hash = generate_password_hash(senha)

    def check_senha(self, senha):
        return check_password_hash(self.senha_hash, senha)


class Imovel(db.Model):
    __tablename__ = 'imoveis'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    tipo_id        = db.Column(db.Integer, db.ForeignKey('tipos_imovel.id'), nullable=False)

    # Identificação
    codigo_ref = db.Column(db.String(20))
    titulo     = db.Column(db.String(200), nullable=False)
    finalidade = db.Column(db.String(30))   # Venda | Locação | Venda e Locação

    # Localização
    cep         = db.Column(db.String(10))
    logradouro  = db.Column(db.String(200))
    numero      = db.Column(db.String(10))
    complemento = db.Column(db.String(60))
    bairro      = db.Column(db.String(100))
    cidade      = db.Column(db.String(100))
    estado      = db.Column(db.String(2))

    # Valores
    preco            = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    valor_condominio = db.Column(db.Numeric(14, 2), default=0)
    valor_iptu       = db.Column(db.Numeric(14, 2), default=0)

    # Medidas
    area_util  = db.Column(db.Float, default=0)
    area_total = db.Column(db.Float, default=0)

    # Características
    quartos   = db.Column(db.Integer, default=0)
    suites    = db.Column(db.Integer, default=0)
    banheiros = db.Column(db.Integer, default=0)
    vagas     = db.Column(db.Integer, default=0)

    # Conteúdo
    descricao = db.Column(db.Text)
    destaque  = db.Column(db.Boolean, default=False)

    # Permuta (só para imóveis à venda): o proprietário aceita outro bem como parte do pagamento
    aceita_permuta = db.Column(db.Boolean, default=False)
    permuta_obs    = db.Column(db.String(300))   # ex: "Aceita apartamento menor em SJC ou veículo"

    @property
    def a_venda(self):
        return self.finalidade in ('Venda', 'Venda e Locação')

    @property
    def mostra_permuta(self):
        return bool(self.aceita_permuta) and self.a_venda

    data_cadastro = db.Column(db.DateTime, default=datetime.utcnow)

    proprietario_id = db.Column(db.Integer, db.ForeignKey('pessoas.id'), nullable=True)

    # Publicação: 'publicado' aparece no site; 'pendente' aguarda aprovação do corretor
    # (cadastros feitos pelo proprietário via WhatsApp ou portal). NULL = publicado.
    status_publicacao = db.Column(db.String(20), default='publicado')
    # Origem do cadastro: Painel | API | WhatsApp | Portal
    origem_cadastro   = db.Column(db.String(20), default='Painel')
    # Alertas antifraude para o corretor revisar (IA, preço, CEP, foto repetida...)
    alerta_moderacao  = db.Column(db.Text)

    fotos        = db.relationship('Foto',      backref='imovel',             lazy=True,
                                   cascade="all, delete-orphan")
    tipo         = db.relationship('TipoImovel', backref='imoveis_deste_tipo', lazy=True)
    proprietario = db.relationship('Pessoa',     backref='imoveis_proprietario', lazy=True,
                                   foreign_keys=[proprietario_id])

    @property
    def pendente(self):
        return self.status_publicacao == 'pendente'

    @staticmethod
    def filtro_publicado():
        """Condição SQL para imóveis visíveis no site público."""
        return db.or_(Imovel.status_publicacao.is_(None),
                      Imovel.status_publicacao != 'pendente')


class Foto(db.Model):
    __tablename__ = 'fotos'
    id          = db.Column(db.Integer, primary_key=True)
    imovel_id   = db.Column(db.Integer, db.ForeignKey('imoveis.id'), nullable=False)
    url         = db.Column(db.String(255), nullable=False)
    principal   = db.Column(db.Boolean, default=False)
    data_upload = db.Column(db.DateTime, default=datetime.utcnow)
    # Hash perceptual (dHash 64 bits em hex) para detectar a mesma foto em outros anúncios
    phash       = db.Column(db.String(16))


TIPOS_PESSOA    = ['Cliente', 'Corretor', 'Proprietário', 'Locatário', 'Interessado', 'Outro']
TIPOS_TELEFONE  = ['Celular', 'WhatsApp', 'Fixo', 'Comercial']


class Pessoa(db.Model):
    __tablename__ = 'pessoas'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    tipo           = db.Column(db.String(20), default='Cliente')
    nome           = db.Column(db.String(150), nullable=False)
    documento      = db.Column(db.String(20))
    email          = db.Column(db.String(120))
    data_nascimento= db.Column(db.Date)
    # Endereço
    cep            = db.Column(db.String(10))
    logradouro     = db.Column(db.String(200))
    numero         = db.Column(db.String(10))
    complemento    = db.Column(db.String(60))
    bairro         = db.Column(db.String(100))
    cidade         = db.Column(db.String(100))
    estado         = db.Column(db.String(2))
    observacoes    = db.Column(db.Text)
    data_cadastro  = db.Column(db.DateTime, default=datetime.utcnow)

    telefones = db.relationship('TelefonePessoa', backref='pessoa', lazy=True,
                                cascade='all, delete-orphan', order_by='TelefonePessoa.id')
    leads     = db.relationship('Lead', backref='pessoa', lazy=True,
                                foreign_keys='Lead.pessoa_id')


class TelefonePessoa(db.Model):
    __tablename__ = 'telefones_pessoa'
    id        = db.Column(db.Integer, primary_key=True)
    pessoa_id = db.Column(db.Integer, db.ForeignKey('pessoas.id'), nullable=False)
    numero    = db.Column(db.String(20), nullable=False)
    tipo      = db.Column(db.String(20), default='Celular')  # Celular|WhatsApp|Fixo|Comercial


class Lead(db.Model):
    __tablename__ = 'leads'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    pessoa_id      = db.Column(db.Integer, db.ForeignKey('pessoas.id'), nullable=True)

    # Dados do contato
    nome     = db.Column(db.String(100), nullable=False)
    telefone = db.Column(db.String(20),  nullable=False)
    email    = db.Column(db.String(120))

    # Classificação
    # Origens válidas: Manual | Site | WhatsApp | Facebook | Instagram
    origem  = db.Column(db.String(30), default='Manual')
    # Status válidos:  Novo | Qualificado | Arquivado | Perdido
    status  = db.Column(db.String(30), default='Novo')

    # Conteúdo
    mensagem = db.Column(db.Text)

    # Perfil de busca (interesse do lead)
    interesse_finalidade  = db.Column(db.String(30))   # Compra | Locação | Ambos
    interesse_tipo_id     = db.Column(db.Integer, db.ForeignKey('tipos_imovel.id'), nullable=True)
    interesse_preco_min   = db.Column(db.Numeric(14, 2))
    interesse_preco_max   = db.Column(db.Numeric(14, 2))
    interesse_quartos_min = db.Column(db.Integer)
    interesse_cidade      = db.Column(db.String(100))
    interesse_bairros     = db.Column(db.String(500))

    data_contato = db.Column(db.DateTime, default=datetime.utcnow)

    interesse_tipo = db.relationship('TipoImovel', lazy=True)


class SuperAdmin(db.Model, UserMixin):
    """Usuário da plataforma ImobiConectaJa — gerencia todas as imobiliárias."""
    __tablename__ = 'superadmins'
    id         = db.Column(db.Integer, primary_key=True)
    nome       = db.Column(db.String(100), nullable=False)
    email      = db.Column(db.String(120), unique=True, nullable=False)
    senha_hash = db.Column(db.String(256))
    criado_em  = db.Column(db.DateTime, default=datetime.utcnow)

    def get_id(self):
        # Prefixo 'sa:' para distinguir do user_loader de Usuario
        return f"sa:{self.id}"

    def set_senha(self, senha):
        self.senha_hash = generate_password_hash(senha)

    def check_senha(self, senha):
        return check_password_hash(self.senha_hash, senha)

    @property
    def is_superadmin(self):
        return True


class BannerSite(db.Model):
    __tablename__ = 'banners_site'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    url_imagem     = db.Column(db.String(255), nullable=False)
    titulo         = db.Column(db.String(100))
    subtitulo      = db.Column(db.String(200))
    ordem          = db.Column(db.Integer, default=0)


class PaginaSite(db.Model):
    """Páginas do site público (institucionais pré-definidas + páginas extras criadas pelo usuário)."""
    __tablename__ = 'paginas_site'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    tipo           = db.Column(db.String(20), default='custom')   # 'institucional' | 'custom'
    slug           = db.Column(db.String(100), nullable=False)
    titulo         = db.Column(db.String(200), nullable=False)
    conteudo       = db.Column(db.Text)
    ativo          = db.Column(db.Boolean, default=True)
    no_menu        = db.Column(db.Boolean, default=False)
    ordem          = db.Column(db.Integer, default=0)


class ImoveCompativel(db.Model):
    """Relação entre um Lead e um Imóvel — resultado do cruzamento de perfil de busca."""
    __tablename__ = 'imoveis_compativeis'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    lead_id        = db.Column(db.Integer, db.ForeignKey('leads.id'),        nullable=False)
    imovel_id      = db.Column(db.Integer, db.ForeignKey('imoveis.id'),      nullable=False)
    # 'compativel' | 'favorito' | 'descartado'
    status         = db.Column(db.String(20), default='compativel', nullable=False)
    email_enviado  = db.Column(db.Boolean, default=False, nullable=False)
    criado_em      = db.Column(db.DateTime, default=datetime.utcnow)

    # Excluir o lead ou o imóvel remove também os vínculos de compatibilidade
    lead   = db.relationship('Lead',   lazy=True,
                             backref=db.backref('compativeis', cascade='all, delete-orphan'))
    imovel = db.relationship('Imovel', lazy=True,
                             backref=db.backref('compativeis', cascade='all, delete-orphan'))

    __table_args__ = (
        db.UniqueConstraint('lead_id', 'imovel_id', name='uq_lead_imovel'),
    )


class MenuLink(db.Model):
    """Links exibidos no menu de navegação do site público."""
    __tablename__ = 'menu_links'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    label          = db.Column(db.String(100), nullable=False)
    url            = db.Column(db.String(255), nullable=False)
    ordem          = db.Column(db.Integer, default=0)
    ativo          = db.Column(db.Boolean, default=True)
    abre_nova_aba  = db.Column(db.Boolean, default=False)

class ConversaBot(db.Model):
    """
    Estado da conversa do bot de WhatsApp, isolado por imobiliária + telefone.
    Fica no banco para sobreviver a deploys e funcionar com vários workers.
    """
    __tablename__ = 'conversas_bot'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    telefone       = db.Column(db.String(30), nullable=False)
    etapa          = db.Column(db.String(20), nullable=False, default='INICIO')
    dados_json     = db.Column(db.Text, default='{}')
    atualizado_em  = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('imobiliaria_id', 'telefone', name='uq_conversa_imob_telefone'),
    )


class UsoIA(db.Model):
    """Consumo mensal de créditos de IA da plataforma, por imobiliária."""
    __tablename__ = 'uso_ia'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    mes            = db.Column(db.String(7), nullable=False)    # 'AAAA-MM'
    usos           = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        db.UniqueConstraint('imobiliaria_id', 'mes', name='uq_uso_ia_imob_mes'),
    )


class BloqueioCadastro(db.Model):
    """
    Bloqueio de cadastros pelo proprietário (bot/portal), por imobiliária.
    tipo: 'telefone' | 'cpf' | 'ip'. expira_em NULL = permanente (bloqueio manual).
    """
    __tablename__ = 'bloqueios_cadastro'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False)
    tipo           = db.Column(db.String(10), nullable=False)
    valor          = db.Column(db.String(64), nullable=False)
    motivo         = db.Column(db.String(200))
    criado_em      = db.Column(db.DateTime, default=datetime.utcnow)
    expira_em      = db.Column(db.DateTime)

    __table_args__ = (
        db.UniqueConstraint('imobiliaria_id', 'tipo', 'valor', name='uq_bloqueio_imob_tipo_valor'),
    )


class TentativaCadastro(db.Model):
    """Eventos do cadastro pelo proprietário, usados nos limites de volume (por imobiliária)."""
    __tablename__ = 'tentativas_cadastro'
    id             = db.Column(db.Integer, primary_key=True)
    imobiliaria_id = db.Column(db.Integer, db.ForeignKey('imobiliarias.id'), nullable=False, index=True)
    chave          = db.Column(db.String(80), nullable=False, index=True)   # ex: 'tel:1288887777', 'ip:1.2.3.4'
    evento         = db.Column(db.String(20), nullable=False)               # cpf_recusado | cadastro | otp_envio | otp_falha
    criado_em      = db.Column(db.DateTime, default=datetime.utcnow, index=True)
