from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, Text, Enum, ForeignKey
from sqlalchemy.orm import relationship
from database import Base
from datetime import datetime
import enum

class StatusEstoque(str, enum.Enum):
    QUARENTENA = "quarentena"
    CONFIRMADO = "confirmado"
    BLOQUEADO = "bloqueado"

class TipoDocumento(str, enum.Enum):
    NFE = "nfe"
    PDF = "pdf"

class NotaFiscal(Base):
    __tablename__ = "notas_fiscais"

    id = Column(Integer, primary_key=True)
    numero_nf = Column(String(20), unique=True, index=True)
    serie = Column(String(10))
    fornecedor = Column(String(255))
    cnpj = Column(String(20), nullable=True)
    endereco = Column(String(255), nullable=True)
    data_emissao = Column(DateTime)
    data_upload = Column(DateTime, default=datetime.utcnow)
    arquivo_original = Column(String(255))
    tipo_documento = Column(Enum(TipoDocumento))
    xml_processado = Column(Text, nullable=True)
    status = Column(String(50), default="processando")
    erros = Column(Text, nullable=True)
    valor_frete = Column(Float, default=0)  # Frete pago nesta compra (rateado por item no cálculo de margem)

    itens = relationship("ItemEstoque", back_populates="nota_fiscal", cascade="all, delete-orphan")

class ItemEstoque(Base):
    __tablename__ = "itens_estoque"

    id = Column(Integer, primary_key=True)
    nf_id = Column(Integer, ForeignKey("notas_fiscais.id"))
    codigo_produto = Column(String(100))
    descricao = Column(String(255))
    quantidade_nf = Column(Float)
    quantidade_confirmada = Column(Float, nullable=True)
    preco_unitario = Column(Float)
    status = Column(Enum(StatusEstoque), default=StatusEstoque.QUARENTENA)
    divergencia = Column(String(100), nullable=True)
    data_criacao = Column(DateTime, default=datetime.utcnow)

    # Campos para integração com Olist
    olist_produto_id = Column(String(100), nullable=True)  # ID do produto na Olist
    olist_sku = Column(String(100), nullable=True)  # SKU do anúncio na Olist
    olist_nome = Column(String(255), nullable=True)  # Nome do anúncio na Olist
    vinculado_em = Column(DateTime, nullable=True)  # Quando foi vinculado
    estoque_olist_atualizado_em = Column(DateTime, nullable=True)  # Última atualização de estoque

    quantidade_olist_enviada = Column(Float, nullable=True)  # Quanto realmente entrou na Olist
    # Subida em voo / sem resposta da Olist: 'enviando' | 'incerto' (None = nada pendente).
    # envio_olist_pendente guarda o que foi pedido à Olist (JSON) para o operador resolver.
    envio_olist_estado = Column(String(20), nullable=True)
    envio_olist_pendente = Column(Text, nullable=True)

    nota_fiscal = relationship("NotaFiscal", back_populates="itens")

class Anuncio(Base):
    __tablename__ = "anuncios"

    id = Column(Integer, primary_key=True)
    codigo_externo = Column(String(100), unique=True)
    titulo = Column(String(255))
    descricao = Column(Text)
    marketplace = Column(String(50))  # olist, mercado_livre, etc
    preco = Column(Float)
    estoque_atual = Column(Integer, default=0)
    data_atualizacao = Column(DateTime, default=datetime.utcnow)

class ConfirmacaoEstoque(Base):
    __tablename__ = "confirmacoes_estoque"

    id = Column(Integer, primary_key=True)
    item_estoque_id = Column(Integer, ForeignKey("itens_estoque.id"))
    quantidade_confirmada = Column(Float)
    divergencia = Column(String(255), nullable=True)
    data_confirmacao = Column(DateTime, default=datetime.utcnow)
    vinculado_olist = Column(String(100), nullable=True)  # SKU do anúncio na Olist
    observacoes = Column(Text, nullable=True)


class VinculoOlist(Base):
    """
    Memória de vínculos: de-para entre a descrição/código de um produto
    na nota fiscal (que varia por fornecedor) e o anúncio na Olist.
    Um mesmo anúncio Olist pode ter vários apelidos (linhas) diferentes.
    """
    __tablename__ = "vinculos_olist"

    id = Column(Integer, primary_key=True)
    # Lado do fornecedor (vem da NF) - usado para casar em notas futuras
    nf_codigo = Column(String(100), index=True, nullable=True)
    nf_descricao = Column(String(255), index=True)
    # Lado da Olist (o anúncio que foi vinculado)
    olist_produto_id = Column(String(100))
    olist_sku = Column(String(100))
    olist_nome = Column(String(255))
    olist_preco = Column(Float, default=0)
    # Metadados
    vezes_usado = Column(Integer, default=1)
    criado_em = Column(DateTime, default=datetime.utcnow)
    atualizado_em = Column(DateTime, default=datetime.utcnow)


class Fornecedor(Base):
    """
    Cadastro centralizado de fornecedores com contatos para notificações
    """
    __tablename__ = "fornecedores"

    id = Column(Integer, primary_key=True)
    nome = Column(String(255), unique=True, index=True)
    cnpj = Column(String(20), nullable=True)
    contato_whatsapp = Column(String(20), nullable=True)  # Formato: 5519978149245
    email = Column(String(255), nullable=True)
    endereco = Column(Text, nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow)
    ativo = Column(Integer, default=1)  # 1 = ativo, 0 = inativo

    historico_compras = relationship("HistoricoCompra", back_populates="fornecedor", cascade="all, delete-orphan")
    notificacoes = relationship("NotificacaoFornecedor", back_populates="fornecedor", cascade="all, delete-orphan")


class Operador(Base):
    """
    Operadores que podem iniciar turno na aplicação.
    """
    __tablename__ = "operadores"

    id = Column(Integer, primary_key=True)
    nome = Column(String(120), unique=True, index=True)
    ativo = Column(Integer, default=1)
    criado_em = Column(DateTime, default=datetime.utcnow)
    pin_hash = Column(Text, nullable=True)  # None = ainda usa o PIN inicial e tem que trocar no 1º acesso


class LogOperacao(Base):
    """
    Auditoria das ações feitas na aplicação por operador/master.
    """
    __tablename__ = "logs_operacao"

    id = Column(Integer, primary_key=True)
    operador_id = Column(Integer, ForeignKey("operadores.id"), nullable=True, index=True)
    operador_nome = Column(String(120), index=True)
    operador_role = Column(String(30), default="operador", index=True)
    acao = Column(String(80), index=True)
    entidade_tipo = Column(String(80), nullable=True, index=True)
    entidade_id = Column(String(120), nullable=True, index=True)
    descricao = Column(String(255), nullable=True)
    detalhes_json = Column(Text, nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow, index=True)


class HistoricoCompra(Base):
    """
    Rastreamento de quais fornecedores forneceram cada produto.
    Criado quando um item de estoque é confirmado (não no upload da NF).
    """
    __tablename__ = "historico_compras"

    id = Column(Integer, primary_key=True)
    fornecedor_id = Column(Integer, ForeignKey("fornecedores.id"), index=True)
    nf_id = Column(Integer, ForeignKey("notas_fiscais.id"), nullable=True)
    produto_codigo = Column(String(100), index=True)
    produto_descricao = Column(String(255))
    quantidade = Column(Float)  # Quantidade confirmada
    data_compra = Column(DateTime, default=datetime.utcnow)
    nf_numero = Column(String(20), nullable=True)

    fornecedor = relationship("Fornecedor", back_populates="historico_compras")


class ConfiguracaoEstoqueMinimo(Base):
    """
    Define o estoque mínimo para cada produto e se deve notificar fornecedores
    """
    __tablename__ = "configuracoes_estoque_minimo"

    id = Column(Integer, primary_key=True)
    produto_codigo = Column(String(100), unique=True, index=True)
    estoque_minimo = Column(Float, default=10)
    notificar_fornecedores = Column(Integer, default=1)  # 1 = ativo, 0 = desativo
    criado_em = Column(DateTime, default=datetime.utcnow)
    atualizado_em = Column(DateTime, default=datetime.utcnow)


class NotificacaoFornecedor(Base):
    """
    Histórico de notificações enviadas aos fornecedores
    Usado para auditoria e evitar envios duplicados
    """
    __tablename__ = "notificacoes_fornecedores"

    id = Column(Integer, primary_key=True)
    fornecedor_id = Column(Integer, ForeignKey("fornecedores.id"))
    produto_codigo = Column(String(100), index=True)
    produto_descricao = Column(String(255))
    quantidade_atual = Column(Float)
    estoque_minimo = Column(Float)
    mensagem = Column(Text)
    telefone_usado = Column(String(20))
    enviado_em = Column(DateTime, default=datetime.utcnow)
    status = Column(String(50), default="enviado")  # enviado, falha, pendente
    erro_mensagem = Column(Text, nullable=True)

    fornecedor = relationship("Fornecedor", back_populates="notificacoes")


class EmbaleFU(Base):
    """
    Inbound do Mercado Livre FULL (lista de separação)
    PDF com produtos já separados fisicamente para envio ao Fulfillment
    """
    __tablename__ = "embaldes_fu"

    id = Column(Integer, primary_key=True)
    nome_embalde = Column(String(255), index=True)
    numero_inbound = Column(String(50), nullable=True, index=True)  # Frete #XXXXX do ML
    total_unidades = Column(Float, nullable=True)  # Total declarado no PDF
    arquivo_original = Column(String(255))
    arquivo_uuid = Column(String(255), unique=True)  # Nome único no sistema
    data_upload = Column(DateTime, default=datetime.utcnow)
    data_limite = Column(DateTime, nullable=True)  # Quando o FULL será enviado (deadline)
    data_encerramento = Column(DateTime, nullable=True)  # Quando foi efetivamente encerrado
    revisao_salva_em = Column(DateTime, nullable=True)  # Primeira revisao congelada
    status = Column(String(50), default="processando")  # processando, encerrado
    observacoes = Column(Text, nullable=True)
    ultimo_item_separacao = Column(Integer, nullable=True)  # item_id onde a separação parou (retomar de onde parou)

    itens = relationship("ItemEmbaleFU", back_populates="embalde", cascade="all, delete-orphan")
    historico_full = relationship("HistoricoFullEmbale", back_populates="embalde", cascade="all, delete-orphan")


class HistoricoFullEmbale(Base):
    """
    Histórico de mudanças na quantidade que vai pro FULL de um item do inbound.
    Registra TODA alteração do campo "Vai pro FULL" (aumento ou redução), para
    auditoria e para alimentar o filtro de itens alterados na revisão.
    """
    __tablename__ = "historico_full_embale"

    id = Column(Integer, primary_key=True)
    embale_id = Column(Integer, ForeignKey("embaldes_fu.id"), index=True)
    item_id = Column(Integer, ForeignKey("itens_embale_fu.id"), index=True)
    titulo_anuncio = Column(String(255))  # snapshot do título no momento da mudança
    sku_inbound = Column(String(100), nullable=True)
    quantidade_anterior = Column(Float, default=0)
    quantidade_nova = Column(Float, default=0)
    tipo = Column(String(20))  # "aumento" ou "reducao"
    criado_em = Column(DateTime, default=datetime.utcnow, index=True)
    # Operador muda o "Vai pro FULL" → pedido "pendente" até o master aprovar; só então vale.
    # None (registros antigos) = aplicado direto.
    status = Column(String(20), nullable=True, index=True)  # pendente | aprovado | recusado
    solicitante = Column(String(120), nullable=True)
    decidido_por = Column(String(120), nullable=True)
    decidido_em = Column(DateTime, nullable=True)

    embalde = relationship("EmbaleFU", back_populates="historico_full")


class ItemEmbaleFU(Base):
    """
    Item dentro de um inbound (lista de separação)
    Vincula-se automaticamente a um anúncio Olist via SKU se existir vínculo
    """
    __tablename__ = "itens_embale_fu"

    id = Column(Integer, primary_key=True)
    embalde_id = Column(Integer, ForeignKey("embaldes_fu.id"))
    titulo_anuncio = Column(String(255), index=True)  # Título do produto (como vem do PDF)
    quantidade_separada = Column(Float)

    # Dados extraídos do PDF do Inbound
    sku_inbound = Column(String(100), nullable=True, index=True)  # SKU declarado no PDF
    codigo_ml = Column(String(100), nullable=True)  # Código ML (ex: GJRN27301)

    # Vinculação automática com Olist
    olist_produto_id = Column(String(100), nullable=True)  # ID do produto Olist
    olist_sku = Column(String(100), nullable=True)  # SKU do anúncio
    olist_nome = Column(String(255), nullable=True)  # Nome exato do anúncio

    # Status da validação
    validado = Column(Integer, default=0)  # 1 = validado, 0 = não validado
    validacao_mensagem = Column(Text, nullable=True)  # Motivo se não validado
    data_validacao = Column(DateTime, nullable=True)

    # Baixa de estoque na Olist (envio pro FULL)
    olist_estoque_antes = Column(Float, nullable=True)  # Saldo na Olist no momento da baixa
    quantidade_baixar = Column(Float, nullable=True)  # Qtd a dar baixa (declarada se houver falta)
    quantidade_baixada = Column(Float, nullable=True)  # Qtd efetivamente baixada na Olist
    falta = Column(Float, nullable=True)  # Quanto faltou (inbound - estoque), se positivo
    baixa_aplicada = Column(Integer, default=0)  # 1 = baixa já aplicada na Olist
    data_baixa = Column(DateTime, nullable=True)

    # Balanço de estoque (correção de erros passados)
    foi_balanceado = Column(Integer, default=0)  # 1 = foi feito balanço
    saldo_disponivel = Column(Float, nullable=True)  # Qtd real - FULL (após balanço)
    data_balanceamento = Column(DateTime, nullable=True)

    # Status em espera (produto bloqueado sem mexer por fatores externos)
    em_espera = Column(Integer, default=0)  # 1 = em espera, 0 = normal
    data_em_espera = Column(DateTime, nullable=True)

    # Excluído da separação ("não vai ser enviado") — fica fora da lista de
    # separação mas é mantido no Histórico FULL (reversível).
    nao_enviar = Column(Integer, default=0)  # 1 = não enviar, 0 = normal
    data_nao_enviar = Column(DateTime, nullable=True)

    # Foto do produto puxada da Olist (anexos), cacheada no item.
    olist_imagem = Column(Text, nullable=True)

    # Escrita na Olist em andamento (baixa_aplicada=2): o que foi pedido e o que vale se entrou ou
    # não (JSON). Se o processo morre ou a Olist não responde, o item fica "incerto" até o operador decidir.
    operacao_pendente = Column(Text, nullable=True)
    # Kit baixado pela metade: componentes que já desceram na Olist (JSON) — a nova tentativa pula.
    componentes_feitos = Column(Text, nullable=True)

    criado_em = Column(DateTime, default=datetime.utcnow)

    embalde = relationship("EmbaleFU", back_populates="itens")


class ApelidoFornecedor(Base):
    """
    Apelido/nome customizado de um fornecedor, compartilhado entre todos os
    usuários (persistido no banco). Mapeia o nome oficial (vindo da NF) para um
    nome curto que o time prefere ver.
    """
    __tablename__ = "apelidos_fornecedores"

    id = Column(Integer, primary_key=True)
    nome_fornecedor = Column(String(255), index=True)
    apelido = Column(String(100))
    criado_em = Column(DateTime, default=datetime.utcnow)
    atualizado_em = Column(DateTime, default=datetime.utcnow)


class PrecoVendaProduto(Base):
    """
    Preço de venda definido manualmente pelo usuário para um produto, usado no
    cálculo de margem. Chave = olist_sku quando vinculado, senão codigo_produto.
    """
    __tablename__ = "precos_venda_produto"

    id = Column(Integer, primary_key=True)
    produto_chave = Column(String(150), unique=True, index=True)  # olist_sku ou codigo_produto
    preco_venda = Column(Float, default=0)
    atualizado_em = Column(DateTime, default=datetime.utcnow)


class CustoProduto(Base):
    """
    Custo unitário oficial de um produto, definido pelo usuário (ex.: importado da
    planilha financeira). É a fonte de verdade do custo na margem dos anúncios do
    Mercado Livre (tem prioridade sobre o custo médio das NFs).
    Chave = SKU do anúncio (ml_item_cache.sku / olist_sku).
    """
    __tablename__ = "custos_produto"

    id = Column(Integer, primary_key=True)
    produto_chave = Column(String(150), unique=True, index=True)  # SKU
    custo = Column(Float, default=0)
    imposto_pct = Column(Float, default=9)
    atualizado_em = Column(DateTime, default=datetime.utcnow)


class CalculoTikTok(Base):
    """Cálculo de rentabilidade TikTok Shop salvo na aba Operação. Entradas + resultado (lucro/margem) congelados."""
    __tablename__ = "tiktok_calculos"

    id = Column(Integer, primary_key=True)
    sku = Column(String(150), index=True)
    produto = Column(String(300))
    preco_venda = Column(Float, default=0)
    custo = Column(Float, default=0)
    embalagem = Column(Float, default=0)
    comissao_pct = Column(Float, default=0)
    imposto_pct = Column(Float, default=0)
    taxa_fixa = Column(Float, default=0)
    afiliado_pct = Column(Float, default=0)
    frete = Column(Float, default=0)
    ads_pct = Column(Float, default=0)
    outros = Column(Float, default=0)
    lucro = Column(Float, default=0)
    margem_pct = Column(Float, default=0)
    classificacao = Column(String(30))
    criado_em = Column(DateTime, default=datetime.utcnow)


class CustoProdutoHistorico(Base):
    """Cada mudança do custo de um SKU com a data a partir da qual vale (UTC). O prejuízo de uma quebra usa o custo
    vigente no dia da conferência: mudar o preço não reescreve o passado. custos_produto guarda o da vigência mais recente."""
    __tablename__ = "custos_produto_historico"

    id = Column(Integer, primary_key=True)
    produto_chave = Column(String(150), index=True, nullable=False)
    custo = Column(Float, nullable=False)
    vigente_desde = Column(DateTime, nullable=False, index=True)
    registrado_em = Column(DateTime, default=datetime.utcnow, nullable=False)
    registrado_por = Column(String(120))


class MercadoLivreItemCache(Base):
    """
    Espelho local do anúncio do Mercado Livre.
    Mantém snapshot normalizado + payloads brutos para a tela responder rápido
    e para a aplicação conseguir detectar/sincronizar mudanças futuras.
    """
    __tablename__ = "ml_item_cache"

    id = Column(Integer, primary_key=True)
    item_id = Column(String(50), unique=True, index=True)
    status = Column(String(50), index=True)
    titulo = Column(String(255))
    sku = Column(String(120), index=True, nullable=True)
    categoria_id = Column(String(80), nullable=True)
    listing_type_id = Column(String(80), nullable=True)
    tipo_anuncio = Column(String(80), nullable=True)
    moeda = Column(String(10), nullable=True)
    preco = Column(Float, nullable=True)
    preco_original = Column(Float, nullable=True)
    preco_promocional = Column(Float, nullable=True)
    # Tarifa de venda do ML guardada no sync (margem sem depender de chamada ao vivo)
    tarifa_valor = Column(Float, nullable=True)
    tarifa_pct = Column(Float, nullable=True)
    tarifa_fixo = Column(Float, nullable=True)
    estoque_disponivel = Column(Integer, nullable=True)
    vendidos = Column(Integer, nullable=True)
    frete_gratis = Column(Integer, default=0)
    frete_custo = Column(Float, nullable=True)
    frete_moeda = Column(String(10), nullable=True)
    logistic_type = Column(String(80), nullable=True)
    flex = Column(Integer, default=0)
    full = Column(Integer, default=0)
    catalog_listing = Column(Integer, nullable=True)  # 1 = anúncio de catálogo
    imagens_total = Column(Integer, default=0)
    imagem_principal = Column(Text, nullable=True)
    thumbnail = Column(Text, nullable=True)
    permalink = Column(Text, nullable=True)
    dimensoes_texto = Column(String(255), nullable=True)
    dimensoes_json = Column(Text, nullable=True)
    sale_terms_json = Column(Text, nullable=True)
    tags_json = Column(Text, nullable=True)
    attributes_json = Column(Text, nullable=True)
    pictures_json = Column(Text, nullable=True)
    description_json = Column(Text, nullable=True)
    prices_json = Column(Text, nullable=True)
    sale_price_json = Column(Text, nullable=True)
    shipping_fee_json = Column(Text, nullable=True)
    shipping_preview_json = Column(Text, nullable=True)
    shipping_tags_json = Column(Text, nullable=True)
    raw_item_json = Column(Text, nullable=True)
    inventory_ids_json = Column(Text, nullable=True)  # inventory_ids do Full (item ou variações)
    embalagem_baixa_vendidos = Column(Integer, nullable=True)  # último vendidos já baixado das embalagens
    ml_last_updated = Column(DateTime, nullable=True)
    ml_last_changed_at = Column(DateTime, nullable=True)
    date_created = Column(DateTime, nullable=True)  # quando o anúncio foi criado no ML
    cache_version = Column(Integer, default=1)
    synced_at = Column(DateTime, default=datetime.utcnow, index=True)
    cache_expires_at = Column(DateTime, nullable=True, index=True)
    last_error = Column(Text, nullable=True)


class MercadoLivreSyncState(Base):
    """
    Estado do último sync de uma visão/listagem do ML.
    Permite servir total/metadata sem bater na API a cada paginação.
    """
    __tablename__ = "ml_sync_state"

    id = Column(Integer, primary_key=True)
    scope = Column(String(80), unique=True, index=True)
    resource = Column(String(80), index=True)
    status = Column(String(50), index=True, nullable=True)
    remote_total = Column(Integer, nullable=True)
    offset = Column(Integer, default=0)
    limit = Column(Integer, default=0)
    synced_at = Column(DateTime, default=datetime.utcnow)
    cache_expires_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)


class MercadoLivreVendaCache(Base):
    """
    Espelho local de cada VENDA (order_item) do Mercado Livre.
    Um registro por (order_id, item_id). Alimenta a tela de "Detalhe de Vendas"
    (lupa ao lado de Vendidos) sem bater na Orders API toda vez, já que a API
    não filtra pedidos por anúncio — o histórico completo fica espelhado aqui e
    é atualizado por sync incremental (por data).
    """
    __tablename__ = "ml_venda_cache"

    id = Column(Integer, primary_key=True)
    order_id = Column(String(40), index=True)
    item_id = Column(String(50), index=True)
    variation_id = Column(String(50), nullable=True)
    pack_id = Column(String(40), nullable=True)          # "carrinho"
    # Comprador
    buyer_id = Column(String(40), nullable=True)
    buyer_nickname = Column(String(120), nullable=True)
    buyer_nome = Column(String(180), nullable=True)
    # Venda
    status = Column(String(40), index=True, nullable=True)  # paid, cancelled...
    date_created = Column(DateTime, index=True, nullable=True)
    date_closed = Column(DateTime, nullable=True)
    quantity = Column(Integer, default=0)
    unit_price = Column(Float, nullable=True)
    item_title = Column(String(255), nullable=True)
    sku = Column(String(120), index=True, nullable=True)
    sale_fee = Column(Float, nullable=True)               # tarifa por unidade (order_item.sale_fee)
    currency = Column(String(10), nullable=True)
    total_paid = Column(Float, nullable=True)             # total pago pelo comprador no pedido
    # Pagamento
    payment_type = Column(String(40), nullable=True)      # credit_card/debit_card/account_money/ticket/bank_transfer
    payment_method_id = Column(String(60), nullable=True) # visa/master/pix/...
    installments = Column(Integer, nullable=True)
    payments_json = Column(Text, nullable=True)
    # Envio (enriquecido via /shipments/{id})
    shipment_id = Column(String(40), nullable=True)
    logistic_type = Column(String(60), nullable=True)     # fulfillment/self_service/cross_docking/drop_off...
    shipping_mode = Column(String(40), nullable=True)
    free_shipping = Column(Integer, default=0)
    shipping_cost = Column(Float, nullable=True)          # custo do frete pro vendedor
    receiver_zip = Column(String(20), nullable=True)
    receiver_city = Column(String(120), nullable=True)
    receiver_state = Column(String(20), nullable=True)
    receiver_name = Column(String(180), nullable=True)
    lead_time_date = Column(DateTime, nullable=True)      # estimativa de entrega
    shipment_synced = Column(Integer, default=0)          # 1 quando shipment já foi enriquecido
    tags_json = Column(Text, nullable=True)
    synced_at = Column(DateTime, default=datetime.utcnow, index=True)


class SkuVendasSnapshot(Base):
    """
    Foto diária do total de vendas (sold_quantity) de cada anúncio do ML.
    Serve para calcular a VELOCIDADE de venda recente (diff entre snapshots),
    que alimenta a Lista de Compra. Um registro por anúncio por dia.
    """
    __tablename__ = "sku_vendas_snapshot"

    id = Column(Integer, primary_key=True)
    item_id = Column(String(50), index=True)
    sku = Column(String(120), index=True)
    vendidos = Column(Integer, default=0)
    criado_em = Column(DateTime, default=datetime.utcnow, index=True)


class OlistEstoqueSnapshot(Base):
    """
    Saldo atual de cada SKU na Olist (o estoque "orgânico" real do vendedor).
    Atualizado em segundo plano (1 chamada por SKU). A Lista de Compra soma este
    saldo ao estoque FULL do ML para o total real do produto.
    """
    __tablename__ = "olist_estoque_snapshot"

    id = Column(Integer, primary_key=True)
    sku = Column(String(120), unique=True, index=True)
    produto_id = Column(String(100), nullable=True)
    saldo = Column(Float, default=0)
    atualizado_em = Column(DateTime, default=datetime.utcnow, index=True)


class Embalagem(Base):
    """
    Um tipo de embalagem em estoque (caixa, envelope, folheto/brinde).
    - criterio='dimensao': caixa casada automaticamente pela dimensão do produto.
    - criterio='toda_venda': item que entra em toda venda (folheto/brinde), 1 por unidade.
    estoque_atual e custo_medio são mantidos pelas compras/movimentos.
    """
    __tablename__ = "embalagens"

    id = Column(Integer, primary_key=True)
    nome = Column(String(150), index=True)
    criterio = Column(String(20), default="dimensao", index=True)  # dimensao | toda_venda
    altura_cm = Column(Float, nullable=True)
    largura_cm = Column(Float, nullable=True)
    comprimento_cm = Column(Float, nullable=True)
    estoque_atual = Column(Integer, default=0)
    estoque_minimo = Column(Integer, default=0)  # alerta de baixa
    custo_medio = Column(Float, default=0)
    url_compra = Column(Text, nullable=True)
    ativo = Column(Integer, default=1)
    observacao = Column(Text, nullable=True)
    criado_em = Column(DateTime, default=datetime.utcnow)
    atualizado_em = Column(DateTime, default=datetime.utcnow)

    compras = relationship("EmbalagemCompra", back_populates="embalagem", cascade="all, delete-orphan")
    movimentos = relationship("EmbalagemMovimento", back_populates="embalagem", cascade="all, delete-orphan")


class EmbalagemCompra(Base):
    """Entrada de estoque (kit): quantidade de unidades + valor total pago."""
    __tablename__ = "embalagem_compras"

    id = Column(Integer, primary_key=True)
    embalagem_id = Column(Integer, ForeignKey("embalagens.id"), index=True)
    quantidade = Column(Integer, default=0)
    valor_total = Column(Float, default=0)
    custo_unitario = Column(Float, default=0)  # valor_total / quantidade
    url = Column(Text, nullable=True)
    observacao = Column(Text, nullable=True)
    data = Column(DateTime, default=datetime.utcnow, index=True)

    embalagem = relationship("Embalagem", back_populates="compras")


class EmbalagemMovimento(Base):
    """Histórico de movimentação: baixa por venda, ajuste manual ou compra."""
    __tablename__ = "embalagem_movimentos"

    id = Column(Integer, primary_key=True)
    embalagem_id = Column(Integer, ForeignKey("embalagens.id"), index=True)
    item_id = Column(String(50), nullable=True, index=True)
    sku = Column(String(120), nullable=True, index=True)
    quantidade = Column(Integer, default=0)  # negativo = consumo
    motivo = Column(String(20), default="venda", index=True)  # venda | ajuste | compra
    descricao = Column(String(255), nullable=True)
    data = Column(DateTime, default=datetime.utcnow, index=True)

    embalagem = relationship("Embalagem", back_populates="movimentos")


class EmbalagemVinculo(Base):
    """Override manual: força uma embalagem (caixa) para um SKU, vencendo o auto-match."""
    __tablename__ = "embalagem_vinculos"

    id = Column(Integer, primary_key=True)
    sku = Column(String(120), unique=True, index=True)
    embalagem_id = Column(Integer, ForeignKey("embalagens.id"), index=True)
    criado_em = Column(DateTime, default=datetime.utcnow)


class ConfiguracaoApp(Base):
    """Config chave/valor genérica do app, para parâmetros editáveis que não justificam tabela própria."""
    __tablename__ = "configuracoes_app"

    chave = Column(String(80), primary_key=True)
    valor = Column(Text, default="")
    atualizado_em = Column(String(40), default="")


class MLNotificacao(Base):
    """
    Auditoria das notificações (webhooks) do Mercado Livre. Guardar aqui permite
    dedup (mesma notificação reenviada), diagnóstico e reprocessamento. O corpo
    cru fica em `payload`. `processado_em` marca quando a integração agiu sobre ela.
    """
    __tablename__ = "ml_notificacoes"

    id = Column(Integer, primary_key=True)
    topic = Column(String(60), default="", index=True)
    resource = Column(String(255), default="")
    resource_id = Column(String(80), default="", index=True)
    user_id = Column(String(40), default="")
    application_id = Column(String(60), default="")
    attempts = Column(Integer, default=0)
    recebido_em = Column(String(40), default="", index=True)
    processado_em = Column(String(40), default="")
    status = Column(String(30), default="recebido")   # recebido | processado | ignorado | erro
    detalhe = Column(Text, default="")
    payload = Column(Text, default="{}")


class NegociacaoShopee(Base):
    """
    Uma rodada de negociação com o gerente de contas da Shopee: as planilhas
    "Pontual - Nível Model" que chegam todo mês e cujas colunas AD (preço) e AE
    (estoque) o sistema preenche pela API. Pode ter mais de um arquivo — às vezes
    o gerente manda o mesmo conteúdo em recortes diferentes.
    """
    __tablename__ = "negociacoes_shopee"

    id = Column(Integer, primary_key=True)
    nome = Column(String(150), default="")
    competencia = Column(String(7), default="", index=True)   # AAAA-MM
    status = Column(String(20), default="preenchida")         # preenchida | pendente
    total_linhas = Column(Integer, default=0)
    total_zerados = Column(Integer, default=0)
    total_multi_campanha = Column(Integer, default=0)
    arquivos = Column(Text, default="[]")                     # JSON: nomes salvos em disco
    erro = Column(Text, default="")
    criado_em = Column(DateTime, default=datetime.utcnow, index=True)

    itens = relationship(
        "NegociacaoShopeeItem", back_populates="negociacao", cascade="all, delete-orphan"
    )


class NegociacaoShopeeItem(Base):
    """
    Uma linha da planilha, no nível model. Guarda o que foi preenchido e também o
    que a Shopee trouxe de própria lavra (preço referência, estoque D-1, Score,
    GMV/dia) — esse dado não existe na API e some quando o arquivo é substituído.
    Os campos que o BI consulta são colunas; o resto fica em `dados_planilha`.
    """
    __tablename__ = "negociacoes_shopee_itens"

    id = Column(Integer, primary_key=True)
    negociacao_id = Column(Integer, ForeignKey("negociacoes_shopee.id"), index=True)

    item_id = Column(String(30), default="", index=True)
    model_id = Column(String(30), default="", index=True)
    sku = Column(String(120), default="", index=True)
    descricao = Column(String(255), default="")

    preco_preenchido = Column(Float, nullable=True)
    estoque_preenchido = Column(Integer, nullable=True)
    estoque_full = Column(Integer, nullable=True)
    campanha_id = Column(String(30), default="")
    campanha_nome = Column(String(120), default="")

    preco_referencia = Column(Float, nullable=True)
    preco_site_d1 = Column(Float, nullable=True)
    estoque_d1 = Column(Integer, nullable=True)
    estoque_full_d1 = Column(Integer, nullable=True)

    dados_planilha = Column(Text, default="{}")   # Score, ADGMV, ADO, Rebate, Cluster...

    negociacao = relationship("NegociacaoShopee", back_populates="itens")


class MLPromocaoStatus(Base):
    """Estado de promoção de cada anúncio do ML, atualizado de hora em hora (aba Sem Promoção)."""
    __tablename__ = "ml_promocao_status"

    item_id = Column(String(50), primary_key=True)
    tem_promocao = Column(Boolean, default=False, nullable=False)
    promocoes_json = Column(Text, default="[]")
    sem_promocao_desde = Column(DateTime, nullable=True)
    ultima_promocao = Column(String(255), nullable=True)   # "Nome (TIPO)"
    verificado_em = Column(DateTime, nullable=True)   # None = nunca verificado com sucesso
    erro = Column(Text, nullable=True)
