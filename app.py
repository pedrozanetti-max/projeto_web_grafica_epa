import base64
import json
import os
import uuid
from functools import wraps
from datetime import datetime
from io import BytesIO

import requests
from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from werkzeug.utils import secure_filename

load_dotenv()

app = Flask(__name__)

app.config["SECRET_KEY"] = os.getenv(
    "SECRET_KEY", "chave-local-grafica-epa-altere-depois"
)

API_URL = os.getenv(
    "API_URL", "http://192.168.0.8:5000"
).strip().rstrip("/")

PROXIES_LOCAIS = {"http": None, "https": None}

app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

# =========================================================
# DOCUMENTOS PUBLICOS
# =========================================================

PASTA_DOCUMENTOS_PUBLICOS = os.path.join(
    app.static_folder, "documentos_publicos"
)

ARQUIVO_DOCUMENTOS_PUBLICOS = os.path.join(
    app.instance_path, "documentos_publicos.json"
)

os.makedirs(PASTA_DOCUMENTOS_PUBLICOS, exist_ok=True)
os.makedirs(app.instance_path, exist_ok=True)

EXTENSOES_DOCUMENTOS = {".pdf", ".png", ".jpg", ".jpeg"}


# =========================================================
# LOGIN E PERMISSOES
# =========================================================

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login"
login_manager.login_message = "Entre no sistema para continuar."
login_manager.login_message_category = "warning"


class UsuarioWeb(UserMixin):

    def __init__(self, id_usuario, nome, perfil="funcionario"):
        self.id = str(id_usuario)
        self.nome = nome
        self.perfil = str(perfil or "funcionario").lower()


@login_manager.user_loader
def carregar_usuario(id_usuario):

    if not session.get("token_jwt"):
        return None

    return UsuarioWeb(
        id_usuario,
        session.get("nome_usuario", "Funcionário"),
        session.get("perfil_usuario", "funcionario"),
    )


def perfil_required(*perfis_permitidos):

    permitidos = {
        str(perfil).lower()
        for perfil in perfis_permitidos
    }

    def decorator(funcao):

        @wraps(funcao)
        def wrapper(*args, **kwargs):

            if not current_user.is_authenticated:
                return login_manager.unauthorized()

            perfil = str(
                getattr(current_user, "perfil", "funcionario")
            ).lower()

            if perfil not in permitidos:

                flash(
                    "Você não tem permissão para acessar esta página.",
                    "warning"
                )

                return redirect(url_for("dashboard"))

            return funcao(*args, **kwargs)

        return wrapper

    return decorator


# =========================================================
# FUNCOES AUXILIARES
# =========================================================

def ler_token(token):

    try:
        parte = token.split(".")[1]
        parte += "=" * (-len(parte) % 4)

        conteudo = base64.urlsafe_b64decode(
            parte.encode("utf-8")
        )

        return json.loads(conteudo.decode("utf-8"))

    except (IndexError, ValueError, json.JSONDecodeError):
        return {}


def chamar_api(
    metodo,
    caminho,
    dados=None,
    parametros=None,
    arquivos=None
):

    cabecalhos = {"Accept": "application/json"}

    token = session.get("token_jwt")

    if token:
        cabecalhos["Authorization"] = f"Bearer {token}"

    return requests.request(
        method=metodo,
        url=f"{API_URL}{caminho}",
        json=dados,
        params=parametros,
        headers=cabecalhos,
        files=arquivos,
        timeout=15,
        proxies=PROXIES_LOCAIS,
    )


def dados_json(resposta):

    try:
        resultado = resposta.json()

        if isinstance(resultado, (dict, list)):
            return resultado

        return {}

    except ValueError:
        return {}


def mensagem_erro(
    resposta,
    mensagem_padrao="Não foi possível concluir a operação."
):

    dados = dados_json(resposta)

    if isinstance(dados, dict):

        return (
            dados.get("msg")
            or dados.get("erro")
            or dados.get("error")
            or dados.get("mensagem")
            or mensagem_padrao
        )

    return mensagem_padrao


def sessao_expirada():

    logout_user()
    session.clear()

    flash(
        "Sua sessão expirou. Entre novamente.",
        "warning"
    )

    return redirect(url_for("login"))


def inteiro_ou_none(valor):

    try:
        return int(valor) if valor not in (None, "") else None

    except (TypeError, ValueError):
        return None


def carregar_documentos_publicos():

    try:
        with open(
            ARQUIVO_DOCUMENTOS_PUBLICOS,
            "r",
            encoding="utf-8"
        ) as arquivo:

            documentos = json.load(arquivo)

        return documentos if isinstance(documentos, list) else []

    except (OSError, json.JSONDecodeError):
        return []


def salvar_documento_publico(documento):

    documentos = carregar_documentos_publicos()

    documentos = [
        item
        for item in documentos
        if str(item.get("id_produto"))
        != str(documento["id_produto"])
    ]

    documentos.append(documento)

    temporario = ARQUIVO_DOCUMENTOS_PUBLICOS + ".tmp"

    with open(
        temporario,
        "w",
        encoding="utf-8"
    ) as arquivo:

        json.dump(
            documentos,
            arquivo,
            ensure_ascii=False,
            indent=2
        )

    os.replace(
        temporario,
        ARQUIVO_DOCUMENTOS_PUBLICOS
    )


def listar_todas_paginas_api(caminho, chave_lista):

    try:
        resposta = chamar_api(
            "GET",
            caminho,
            parametros={"page": 1}
        )

        if resposta.status_code != 200:
            return []

        dados = dados_json(resposta)

        if not isinstance(dados, dict):
            return []

        itens = dados.get(chave_lista, [])

        if not isinstance(itens, list):
            return []

        total_paginas = max(
            1,
            inteiro_ou_none(dados.get("total_pages")) or 1
        )

        for pagina in range(2, total_paginas + 1):

            resposta_pagina = chamar_api(
                "GET",
                caminho,
                parametros={"page": pagina}
            )

            if resposta_pagina.status_code != 200:
                break

            dados_pagina = dados_json(resposta_pagina)

            if not isinstance(dados_pagina, dict):
                break

            novos_itens = dados_pagina.get(chave_lista, [])

            if not isinstance(novos_itens, list):
                break

            itens.extend(novos_itens)

        return itens

    except requests.RequestException:
        return []


def listar_materiais_api():
    return listar_todas_paginas_api(
        "/material",
        "materiais"
    )


def listar_produtos_api():
    return listar_todas_paginas_api(
        "/produto",
        "produtos"
    )


def listar_equipes_api():
    return listar_todas_paginas_api(
        "/equipe",
        "lista_equipe"
    )


def listar_minhas_equipes_api():

    try:
        resposta = chamar_api(
            "GET",
            "/equipe/minhas"
        )

        if resposta.status_code == 200:

            equipes = dados_json(resposta).get(
                "equipes", []
            )

            return equipes if isinstance(equipes, list) else []

    except requests.RequestException:
        pass

    return []


def listar_jobs_api():
    return listar_todas_paginas_api(
        "/jobs",
        "jobs"
    )

@app.context_processor
def injetar_equipes_usuario():
    if current_user.is_authenticated and current_user.perfil != "admin":
        try:
            equipes = listar_minhas_equipes_api()
            nomes = [e.get("nome_equipe") for e in equipes if e.get("nome_equipe")]
            return {"minhas_equipes_usuario": ", ".join(nomes)}
        except Exception:
            return {"minhas_equipes_usuario": ""}
    return {"minhas_equipes_usuario": ""}


@app.route("/producao/<int:id_producao>/imagens", methods=["POST"])
@login_required
@perfil_required("funcionario", "usuario")
def enviar_imagens_producao_web(id_producao):
    arquivos = []
    for arquivo in request.files.getlist("imagens"):
        if arquivo and arquivo.filename:
            arquivos.append((
                "imagens",
                (arquivo.filename, arquivo.stream, arquivo.mimetype or "application/octet-stream")
            ))

    if not arquivos:
        flash("Selecione pelo menos uma imagem.", "warning")
        return redirect(url_for("producao"))

    try:
        resposta = chamar_api("POST", f"/producao/{id_producao}/imagens", arquivos=arquivos)
        if resposta.status_code == 401:
            return sessao_expirada()
        if resposta.status_code == 201:
            flash("Imagem(ns) da produção enviada(s) com sucesso!", "success")
        else:
            flash(mensagem_erro(resposta, "Não foi possível enviar as imagens."), "danger")
    except requests.RequestException:
        flash("Não foi possível conectar à API.", "danger")

    return redirect(url_for("producao"))


@app.route("/producao/<int:id_producao>/imagens/<path:nome_arquivo>")
@login_required
def imagem_producao_web(id_producao, nome_arquivo):
    try:
        resposta = chamar_api("GET", f"/producao/{id_producao}/imagens/{nome_arquivo}")
        if resposta.status_code == 401:
            return sessao_expirada()
        if resposta.status_code != 200:
            abort(resposta.status_code)

        return Response(
            resposta.content,
            content_type=resposta.headers.get("Content-Type", "application/octet-stream"),
            headers={"Content-Disposition": "inline"},
        )
    except requests.RequestException:
        abort(503)


def listar_funcionarios_api():

    try:
        resposta = chamar_api(
            "GET",
            "/usuarios"
        )

        if resposta.status_code == 200:

            resultado = dados_json(resposta)

            return resultado if isinstance(resultado, list) else []

    except requests.RequestException:
        pass

    return []


# =========================================================
# INICIO, LOGIN E CADASTRO
# =========================================================

@app.route("/")
def inicio():
    return redirect(url_for("documentos_publicos"))


@app.route("/login", methods=["GET", "POST"])
def login():

    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    if request.method == "POST":

        email = (
            request.form.get("email") or ""
        ).strip()

        senha = request.form.get("senha") or ""

        if not email or not senha:

            flash(
                "Informe o e-mail e a senha.",
                "danger"
            )

            return render_template("login.html")

        try:
            resposta = chamar_api(
                "POST",
                "/login",
                dados={
                    "email": email,
                    "senha": senha
                }
            )

            dados = dados_json(resposta)

            if (
                resposta.status_code == 200
                and dados.get("access_token")
            ):

                token = dados["access_token"]

                informacoes = ler_token(token)

                id_usuario = (
                    informacoes.get("id_funcinario")
                    or informacoes.get("sub")
                    or email
                )

                nome_usuario = (
                    informacoes.get("nome")
                    or email.split("@")[0]
                )

                perfil_usuario = str(
                    informacoes.get("perfil")
                    or "funcionario"
                ).lower()

                session.clear()

                session["token_jwt"] = token
                session["nome_usuario"] = nome_usuario
                session["id_usuario"] = str(id_usuario)
                session["perfil_usuario"] = perfil_usuario

                login_user(
                    UsuarioWeb(
                        id_usuario,
                        nome_usuario,
                        perfil_usuario
                    )
                )

                flash(
                    f"Bem-vindo(a), {nome_usuario}!",
                    "success"
                )

                return redirect(url_for("dashboard"))

            flash(
                mensagem_erro(
                    resposta,
                    "E-mail ou senha inválidos."
                ),
                "danger"
            )

        except requests.RequestException:

            flash(
                f"Não foi possível conectar à API em {API_URL}. Confira se ela está ligada.",
                "danger"
            )

    return render_template("login.html")


@app.route("/cadastro", methods=["GET", "POST"])
def _sistema_ja_tem_admin():
    try:
        resp = chamar_api("GET", "/usuarios/existe-admin")
        if resp.status_code == 200:
            return bool(dados_json(resp).get("existe_admin"))
    except requests.RequestException:
        pass
    return True  # Por segurança, se a API falhar, assume que já existe


@app.route("/cadastro", methods=["GET", "POST"])
@app.route("/usuarios", methods=["GET", "POST"])
def cadastro():

    ja_tem_admin = _sistema_ja_tem_admin()

    # Se já existe admin, apenas um admin logado pode acessar o cadastro
    if ja_tem_admin:
        if not current_user.is_authenticated:
            flash("O cadastro público está desativado. Solicite acesso a um administrador.", "warning")
            return redirect(url_for("login"))

        if getattr(current_user, "perfil", "") != "admin":
            flash("Acesso negado: somente administradores podem cadastrar usuários.", "danger")
            return redirect(url_for("dashboard"))

    if request.method == "GET":
        return render_template("cadastro.html", primeiro_acesso=not ja_tem_admin)

    nome = (request.form.get("nome") or "").strip()
    email = (request.form.get("email") or "").strip()
    cpf = "".join(
        caractere
        for caractere in (request.form.get("cpf") or "")
        if caractere.isdigit()
    )
    senha = request.form.get("senha") or ""
    confirmar_senha = request.form.get("confirmar_senha") or ""
    perfil = (request.form.get("perfil") or "funcionario").strip()

    if not all((nome, email, cpf, senha)):
        flash("Preencha nome, CPF, e-mail e senha.", "danger")
        return render_template("cadastro.html", primeiro_acesso=not ja_tem_admin)

    if len(cpf) != 11:
        flash("O CPF deve conter 11 números.", "danger")
        return render_template("cadastro.html", primeiro_acesso=not ja_tem_admin)

    if senha != confirmar_senha:
        flash("A senha e a confirmação estão diferentes.", "danger")
        return render_template("cadastro.html", primeiro_acesso=not ja_tem_admin)

    try:
        payload = {
            "nome": nome,
            "email": email,
            "cpf": cpf,
            "senha": senha,
        }
        if ja_tem_admin:
            payload["perfil"] = perfil

        resposta = chamar_api(
            "POST",
            "/usuarios",
            dados=payload
        )

        if resposta.status_code == 201:
            if not ja_tem_admin:
                flash("Administrador inicial criado com sucesso! Faça login para começar.", "success")
                return redirect(url_for("login"))

            flash("Novo usuário cadastrado com sucesso!", "success")
            return redirect(url_for("funcionarios"))

        flash(
            mensagem_erro(
                resposta,
                "Não foi possível realizar o cadastro."
            ),
            "danger"
        )

    except requests.RequestException:
        flash("Não foi possível conectar à API.", "danger")

    return render_template("cadastro.html", primeiro_acesso=not ja_tem_admin)


@app.route("/funcionarios/<int:id_usuario>/perfil", methods=["POST"])
@login_required
@perfil_required("admin")
def alterar_perfil_web(id_usuario):

    novo_perfil = (request.form.get("perfil") or "").strip()

    try:
        resposta = chamar_api(
            "PUT",
            f"/usuarios/{id_usuario}/perfil",
            dados={"perfil": novo_perfil}
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:
            flash("Papel do usuário atualizado com sucesso!", "success")
        else:
            flash(
                mensagem_erro(resposta, "Não foi possível alterar o papel."),
                "danger"
            )

    except requests.RequestException:
        flash("Não foi possível conectar à API.", "danger")

    return redirect(url_for("funcionarios"))



@app.route("/sair")
@login_required
def sair():

    logout_user()
    session.clear()

    flash(
        "Você saiu do sistema.",
        "info"
    )

    return redirect(url_for("documentos_publicos"))


# =========================================================
# DASHBOARD
# =========================================================

@app.route("/dashboard")
@login_required
def dashboard():

    try:
        resposta = chamar_api(
            "GET",
            "/dashboard/indicadores"
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            indicadores = dados_json(
                resposta
            ).get("indicadores", {})

            return render_template(
                "dashboard.html",
                indicadores=indicadores
            )

        flash(
            mensagem_erro(
                resposta,
                "Não foi possível carregar o painel."
            ),
            "warning"
        )

    except requests.RequestException:

        flash(
            "A API está indisponível. O painel não conseguiu carregar os indicadores.",
            "danger"
        )

    return render_template(
        "dashboard.html",
        indicadores={}
    )


# =========================================================
# FUNCIONARIOS
# SOMENTE ADMINISTRADORES
# =========================================================

@app.route("/funcionarios")
@login_required
@perfil_required("admin")
def funcionarios():

    try:
        resposta = chamar_api(
            "GET",
            "/usuarios"
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            lista = dados_json(resposta)

            if isinstance(lista, list):

                return render_template(
                    "funcionarios.html",
                    funcionarios=lista
                )

        flash(
            mensagem_erro(
                resposta,
                "Não foi possível carregar os funcionários."
            ),
            "warning"
        )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API.",
            "danger"
        )

    return render_template(
        "funcionarios.html",
        funcionarios=[]
    )


# =========================================================
# EQUIPES E MEMBROS
# SOMENTE ADMINISTRADORES
# =========================================================

@app.route("/equipes")
@app.route("/equipe")
@login_required
@perfil_required("admin")
def equipes():

    pagina = max(
        1,
        request.args.get("page", 1, type=int)
    )

    try:
        resposta = chamar_api(
            "GET",
            "/equipe",
            parametros={"page": pagina}
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            dados = dados_json(resposta)

            return render_template(
                "equipes.html",
                equipes=dados.get("lista_equipe", []),
                pagina=dados.get("current_page", 1),
                total_paginas=max(
                    1,
                    dados.get("total_pages", 1)
                ),
                total=dados.get("total_equipe", 0)
            )

        flash(
            mensagem_erro(
                resposta,
                "Não foi possível listar as equipes."
            ),
            "warning"
        )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API para carregar as equipes.",
            "danger"
        )

    return render_template(
        "equipes.html",
        equipes=[],
        pagina=1,
        total_paginas=1,
        total=0
    )


@app.route("/equipes/nova", methods=["GET", "POST"])
@login_required
@perfil_required("admin")
def nova_equipe():

    if request.method == "POST":

        cpf = "".join(
            caractere
            for caractere in (
                request.form.get("cpf") or ""
            )
            if caractere.isdigit()
        )

        nome_equipe = (
            request.form.get("nome_equipe") or ""
        ).strip()

        if not cpf or not nome_equipe:

            flash(
                "Informe o CPF do responsável e o nome da equipe.",
                "danger"
            )

            return render_template("equipe_form.html")

        try:
            resposta = chamar_api(
                "POST",
                "/equipe",
                dados={
                    "cpf": cpf,
                    "nome_equipe": nome_equipe
                }
            )

            if resposta.status_code == 201:

                flash(
                    "Equipe cadastrada com sucesso!",
                    "success"
                )

                return redirect(url_for("equipes"))

            if resposta.status_code == 401:
                return sessao_expirada()

            flash(
                mensagem_erro(
                    resposta,
                    "Não foi possível cadastrar a equipe."
                ),
                "danger"
            )

        except requests.RequestException:

            flash(
                "Não foi possível conectar à API.",
                "danger"
            )

    return render_template("equipe_form.html")


@app.route("/equipes/<int:id_equipe>")
@login_required
@perfil_required("admin")
def detalhe_equipe(id_equipe):

    try:
        resposta = chamar_api(
            "GET",
            f"/api/equipe/{id_equipe}"
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            return render_template(
                "equipe_detalhe.html",
                equipe=dados_json(resposta)
            )

        flash(
            mensagem_erro(
                resposta,
                "Equipe não encontrada."
            ),
            "warning"
        )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API.",
            "danger"
        )

    return redirect(url_for("equipes"))


@app.route(
    "/equipes/<int:id_equipe>/membros/adicionar",
    methods=["POST"]
)
@login_required
@perfil_required("admin")
def adicionar_membro(id_equipe):

    cpf = "".join(
        caractere
        for caractere in (
            request.form.get("cpf") or ""
        )
        if caractere.isdigit()
    )

    try:
        resposta = chamar_api(
            "POST",
            f"/equipe/{id_equipe}/membros",
            dados={"cpf": cpf}
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 201:

            flash(
                mensagem_erro(
                    resposta,
                    "Funcionário adicionado à equipe."
                ),
                "success"
            )

        else:

            flash(
                mensagem_erro(
                    resposta,
                    "Não foi possível adicionar o funcionário."
                ),
                "danger"
            )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API.",
            "danger"
        )

    return redirect(
        url_for(
            "detalhe_equipe",
            id_equipe=id_equipe
        )
    )


@app.route(
    "/equipes/<int:id_equipe>/membros/trocar",
    methods=["POST"]
)
@login_required
@perfil_required("admin")
def trocar_membro(id_equipe):

    cpf_antigo = "".join(
        caractere
        for caractere in (
            request.form.get("cpf_antigo") or ""
        )
        if caractere.isdigit()
    )

    cpf_novo = "".join(
        caractere
        for caractere in (
            request.form.get("cpf_novo") or ""
        )
        if caractere.isdigit()
    )

    try:
        resposta = chamar_api(
            "PUT",
            f"/equipe/{id_equipe}/membros",
            dados={
                "cpf_antigo": cpf_antigo,
                "cpf_novo": cpf_novo
            }
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            flash(
                mensagem_erro(
                    resposta,
                    "Membro substituído com sucesso."
                ),
                "success"
            )

        else:

            flash(
                mensagem_erro(
                    resposta,
                    "Não foi possível substituir o membro."
                ),
                "danger"
            )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API.",
            "danger"
        )

    return redirect(
        url_for(
            "detalhe_equipe",
            id_equipe=id_equipe
        )
    )


@app.route(
    "/equipes/<int:id_equipe>/membros/<int:id_funcionario>/remover",
    methods=["POST"]
)
@login_required
@perfil_required("admin")
def remover_membro(id_equipe, id_funcionario):

    try:
        resposta = chamar_api(
            "DELETE",
            f"/equipe/{id_equipe}/membros/{id_funcionario}"
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            flash(
                "Membro removido da equipe.",
                "success"
            )

        else:

            flash(
                mensagem_erro(
                    resposta,
                    "Não foi possível remover o membro."
                ),
                "danger"
            )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API.",
            "danger"
        )

    return redirect(
        url_for(
            "detalhe_equipe",
            id_equipe=id_equipe
        )
    )


# =========================================================
# JOBS
# SOMENTE ADMINISTRADORES
# =========================================================

@app.route("/jobs", methods=["GET", "POST"])
@login_required
@perfil_required("admin")
def jobs():

    pagina = max(
        1,
        request.args.get("page", 1, type=int)
    )

    if request.method == "POST":

        descricao = (
            request.form.get("descricao") or ""
        ).strip()

        formato = (
            request.form.get("formato") or "Padrão"
        ).strip() or "Padrão"

        if not descricao:

            flash(
                "A descrição do Job é obrigatória.",
                "danger"
            )

            return redirect(url_for("jobs"))

        try:
            resposta = chamar_api(
                "POST",
                "/jobs",
                dados={
                    "descricao": descricao,
                    "formato": formato
                }
            )

            if resposta.status_code == 401:
                return sessao_expirada()

            if resposta.status_code == 201:

                flash(
                    "Job cadastrado com sucesso!",
                    "success"
                )

                return redirect(url_for("jobs"))

            flash(
                mensagem_erro(
                    resposta,
                    "Não foi possível cadastrar o Job."
                ),
                "danger"
            )

        except requests.RequestException:

            flash(
                "Não foi possível conectar à API para cadastrar o Job.",
                "danger"
            )

        return redirect(url_for("jobs"))

    try:
        resposta = chamar_api(
            "GET",
            "/jobs",
            parametros={"page": pagina}
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            dados = dados_json(resposta)

            return render_template(
                "jobs.html",
                jobs=dados.get("jobs", []),
                current_page=dados.get("current_page", 1),
                total_pages=max(
                    1,
                    dados.get("total_pages", 1)
                ),
                total_items=dados.get("total_items", 0)
            )

        flash(
            mensagem_erro(
                resposta,
                "Não foi possível carregar os Jobs."
            ),
            "warning"
        )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API para carregar os Jobs.",
            "danger"
        )

    return render_template(
        "jobs.html",
        jobs=[],
        current_page=1,
        total_pages=1,
        total_items=0
    )


@app.route(
    "/jobs/<int:id_job>/imagens",
    methods=["POST"]
)
@login_required
@perfil_required("admin")
def enviar_imagens_job_web(id_job):

    arquivos = []

    for arquivo in request.files.getlist("imagens"):

        if arquivo and arquivo.filename:

            arquivos.append((
                "imagens",
                (
                    arquivo.filename,
                    arquivo.stream,
                    arquivo.mimetype or "application/octet-stream"
                )
            ))

    if not arquivos:

        flash(
            "Selecione pelo menos uma imagem.",
            "warning"
        )

        return redirect(url_for("jobs"))

    try:
        resposta = chamar_api(
            "POST",
            f"/jobs/{id_job}/imagens",
            arquivos=arquivos
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 201:

            flash(
                "Imagens enviadas ao Job com sucesso!",
                "success"
            )

        else:

            flash(
                mensagem_erro(
                    resposta,
                    "Não foi possível enviar as imagens."
                ),
                "danger"
            )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API para enviar as imagens.",
            "danger"
        )

    return redirect(url_for("jobs"))


@app.route(
    "/jobs/<int:id_job>/imagens/<int:id_imagem>"
)
@login_required

def imagem_job_web(id_job, id_imagem):

    return _buscar_imagem_job(
        id_job,
        id_imagem
    )


@app.route(
    "/produtos/<int:id_produto>/job-imagens/<int:id_job>/<int:id_imagem>"
)
@login_required
def imagem_job_no_produto(
    id_produto,
    id_job,
    id_imagem
):

    return _buscar_imagem_job(
        id_job,
        id_imagem,
        id_produto=id_produto
    )


def _buscar_imagem_job(
    id_job,
    id_imagem,
    id_produto=None
):

    download = request.args.get(
        "download",
        "0"
    )

    parametros = {
        "download": download
    }

    if id_produto is not None:
        parametros["id_produto"] = id_produto

    try:
        resposta = chamar_api(
            "GET",
            f"/jobs/{id_job}/imagens/{id_imagem}",
            parametros=parametros
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code != 200:
            abort(resposta.status_code)

        return Response(
            resposta.content,
            content_type=resposta.headers.get(
                "Content-Type",
                "application/octet-stream"
            ),
            headers={
                "Content-Disposition": resposta.headers.get(
                    "Content-Disposition",
                    "inline"
                )
            }
        )

    except requests.RequestException:
        abort(503)


@app.route(
    "/jobs/<int:id_job>/status",
    methods=["POST"]
)
@login_required
@perfil_required("admin")
def atualizar_status_job_web(id_job):

    novo_status = (
        request.form.get("status") or ""
    ).strip()

    permitidos = {
        "Aguardando Produção",
        "Em Produção",
        "Concluído"
    }

    if novo_status not in permitidos:

        flash(
            "Status inválido.",
            "danger"
        )

        return redirect(url_for("jobs"))

    try:
        resposta = chamar_api(
            "PUT",
            f"/job/{id_job}/status",
            dados={"status": novo_status}
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            flash(
                f"Status do Job #{id_job} atualizado com sucesso!",
                "success"
            )

        else:

            flash(
                mensagem_erro(
                    resposta,
                    "Não foi possível atualizar o status."
                ),
                "danger"
            )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API para atualizar o status.",
            "danger"
        )

    return redirect(url_for("jobs"))


# =========================================================
# PRODUTOS
# ADMINISTRADOR E FUNCIONÁRIO CONSULTAM
# =========================================================

@app.route("/produtos")
@login_required
def produtos():

    pagina = max(
        1,
        request.args.get("page", 1, type=int)
    )

    try:
        resposta = chamar_api(
            "GET",
            "/produto",
            parametros={"page": pagina}
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            dados = dados_json(resposta)

            return render_template(
                "produtos.html",
                produtos=dados.get("produtos", []),
                pagina=dados.get("current_page", 1),
                total_paginas=max(
                    1,
                    dados.get("total_pages", 1)
                ),
                total=dados.get("total_items", 0)
            )

        flash(
            mensagem_erro(
                resposta,
                "Não foi possível listar os produtos."
            ),
            "warning"
        )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API.",
            "danger"
        )

    return render_template(
        "produtos.html",
        produtos=[],
        pagina=1,
        total_paginas=1,
        total=0
    )


# =========================================================
# CADASTRO DE PRODUTOS
# SOMENTE FUNCIONÁRIOS
# =========================================================

@app.route(
    "/produtos/novo",
    methods=["GET", "POST"]
)
@login_required
@perfil_required("funcionario", "usuario")
def novo_produto():

    jobs_disponiveis = listar_jobs_api()
    materiais_disponiveis = listar_materiais_api()
    equipes_disponiveis = listar_minhas_equipes_api()

    if request.method == "POST":

        descricao = (
            request.form.get("descricao") or ""
        ).strip()

        quantidade = (
            request.form.get("quantidade_planejada") or ""
        ).strip()

        formato = (
            request.form.get("formato") or "Padrão"
        ).strip() or "Padrão"

        job_id = inteiro_ou_none(
            request.form.get("job_id")
        )

        equipe_id = inteiro_ou_none(
            request.form.get("fk_id_equipe")
        )

        material_id = inteiro_ou_none(
            request.form.get("material_id")
        )

        if not all((
            descricao,
            quantidade,
            job_id,
            equipe_id
        )):

            flash(
                "Selecione o Job e a equipe, e preencha os dados do produto.",
                "danger"
            )

        else:

            dados = {
                "job_id": job_id,
                "fk_id_equipe": equipe_id,
                "descricao": descricao,
                "quantidade_planejada": quantidade,
                "formato": formato
            }

            if material_id:
                dados["material_id"] = material_id

            try:
                resposta = chamar_api(
                    "POST",
                    "/produto",
                    dados=dados
                )

                if resposta.status_code == 401:
                    return sessao_expirada()

                if resposta.status_code == 201:

                    flash(
                        "Produto atribuído à equipe com sucesso!",
                        "success"
                    )

                    return redirect(url_for("produtos"))

                flash(
                    mensagem_erro(
                        resposta,
                        "Não foi possível cadastrar o produto."
                    ),
                    "danger"
                )

            except requests.RequestException:

                flash(
                    "Não foi possível conectar à API.",
                    "danger"
                )

    return render_template(
        "produto_form.html",
        jobs=jobs_disponiveis,
        materiais=materiais_disponiveis,
        equipes=equipes_disponiveis
    )


# =========================================================
# ENVIO DE DOCUMENTO DO PRODUTO
# =========================================================

@app.route(
    "/produtos/<int:id_produto>/arquivo",
    methods=["POST"]
)
@login_required
def enviar_arquivo_produto(id_produto):

    arquivo = request.files.get("arquivo")

    if not arquivo or not arquivo.filename:

        flash(
            "Escolha um arquivo PDF, PNG ou JPG.",
            "warning"
        )

        return redirect(url_for("produtos"))

    nome_original = os.path.basename(
        arquivo.filename.replace("\\", "/")
    )

    nome_seguro = secure_filename(nome_original)

    extensao = os.path.splitext(
        nome_seguro
    )[1].lower()

    if extensao not in EXTENSOES_DOCUMENTOS:

        flash(
            "Formato inválido. Envie PDF, PNG ou JPG.",
            "danger"
        )

        return redirect(url_for("produtos"))

    conteudo = arquivo.read()

    if not conteudo:

        flash(
            "O arquivo está vazio.",
            "warning"
        )

        return redirect(url_for("produtos"))

    nome_publico = (
        f"produto_{id_produto}_{uuid.uuid4().hex}{extensao}"
    )

    try:
        resposta = chamar_api(
            "POST",
            f"/produto/{id_produto}/upload",
            arquivos={
                "arquivo": (
                    nome_original,
                    BytesIO(conteudo),
                    arquivo.mimetype or "application/octet-stream"
                )
            }
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            caminho_publico = os.path.join(
                PASTA_DOCUMENTOS_PUBLICOS,
                nome_publico
            )

            with open(
                caminho_publico,
                "wb"
            ) as destino:

                destino.write(conteudo)

            salvar_documento_publico({
                "id_produto": id_produto,
                "nome_original": nome_original,
                "arquivo_nome": nome_publico,
                "extensao": extensao.lstrip("."),
                "data_envio": datetime.now().strftime(
                    "%d/%m/%Y %H:%M"
                )
            })

            flash(
                "Arquivo enviado e publicado com sucesso!",
                "success"
            )

        else:

            flash(
                mensagem_erro(
                    resposta,
                    "Não foi possível enviar o arquivo."
                ),
                "danger"
            )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API.",
            "danger"
        )

    except OSError:

        app.logger.exception(
            "Erro ao publicar documento na WEB."
        )

        flash(
            "A API recebeu o arquivo, mas a publicação na WEB falhou.",
            "warning"
        )

    return redirect(url_for("produtos"))


# =========================================================
# DOCUMENTOS PUBLICOS
# =========================================================

@app.route("/documentos")
def documentos_publicos():

    documentos = carregar_documentos_publicos()

    documentos = [
        documento
        for documento in reversed(documentos)
        if os.path.isfile(
            os.path.join(
                PASTA_DOCUMENTOS_PUBLICOS,
                documento.get("arquivo_nome", "")
            )
        )
    ]

    return render_template(
        "documentos_publicos.html",
        documentos=documentos
    )


@app.route(
    "/documentos/arquivo/<path:nome_arquivo>"
)
def arquivo_publico(nome_arquivo):

    nome_seguro = secure_filename(
        os.path.basename(nome_arquivo)
    )

    if nome_seguro != nome_arquivo:
        abort(404)

    extensao = os.path.splitext(
        nome_seguro
    )[1].lower()

    if extensao not in EXTENSOES_DOCUMENTOS:
        abort(404)

    return send_from_directory(
        PASTA_DOCUMENTOS_PUBLICOS,
        nome_seguro,
        as_attachment=False,
        conditional=True
    )


# =========================================================
# MATERIAIS
# SOMENTE ADMINISTRADORES
# =========================================================

@app.route("/materiais")
@login_required
@perfil_required("admin")
def materiais():

    pagina = max(
        1,
        request.args.get("page", 1, type=int)
    )

    try:
        resposta = chamar_api(
            "GET",
            "/material",
            parametros={"page": pagina}
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            dados = dados_json(resposta)

            return render_template(
                "materiais.html",
                materiais=dados.get("materiais", []),
                pagina=dados.get("current_page", 1),
                total_paginas=max(
                    1,
                    dados.get("total_pages", 1)
                ),
                total=dados.get("total_items", 0)
            )

        flash(
            mensagem_erro(
                resposta,
                "Não foi possível listar os materiais."
            ),
            "warning"
        )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API.",
            "danger"
        )

    return render_template(
        "materiais.html",
        materiais=[],
        pagina=1,
        total_paginas=1,
        total=0
    )


@app.route(
    "/materiais/novo",
    methods=["GET", "POST"]
)
@login_required
@perfil_required("admin")
def novo_material():

    produtos_disponiveis = listar_produtos_api()

    if request.method == "POST":

        descricao = (
            request.form.get("descricao_material") or ""
        ).strip()

        unidade = (
            request.form.get("unidade_medida") or ""
        ).strip()

        produto_id = inteiro_ou_none(
            request.form.get("fk_id_produto")
        )

        if not descricao or not unidade:

            flash(
                "Preencha a descrição e a unidade de medida.",
                "danger"
            )

            return render_template(
                "material_form.html",
                produtos=produtos_disponiveis
            )

        dados = {
            "descricao_material": descricao,
            "unidade_medida": unidade
        }

        if produto_id:
            dados["fk_id_produto"] = produto_id

        try:
            resposta = chamar_api(
                "POST",
                "/material",
                dados=dados
            )

            if resposta.status_code == 401:
                return sessao_expirada()

            if resposta.status_code == 201:

                flash(
                    "Material cadastrado com sucesso!",
                    "success"
                )

                return redirect(url_for("materiais"))

            flash(
                mensagem_erro(
                    resposta,
                    "Não foi possível cadastrar o material."
                ),
                "danger"
            )

        except requests.RequestException:

            flash(
                "Não foi possível conectar à API.",
                "danger"
            )

    return render_template(
        "material_form.html",
        produtos=produtos_disponiveis
    )


# =========================================================
# PRODUCAO
# ADMINISTRADOR E FUNCIONÁRIO CONSULTAM
# =========================================================

@app.route("/producao")
@login_required
def producao():

    pagina = max(
        1,
        request.args.get("page", 1, type=int)
    )

    data_filtro = (
        request.args.get("data_producao") or ""
    ).strip()

    funcionario_filtro = (
        request.args.get("fk_id_funcinario") or ""
    ).strip()

    parametros = {
        "page": pagina
    }

    if data_filtro:
        parametros["data_producao"] = data_filtro

    if funcionario_filtro:
        parametros["fk_id_funcinario"] = funcionario_filtro

    try:
        resposta = chamar_api(
            "GET",
            "/producao",
            parametros=parametros
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            dados = dados_json(resposta)

            return render_template(
                "producao.html",
                producoes=dados.get("producao", []),
                pagina=dados.get("current_page", 1),
                total_paginas=max(
                    1,
                    dados.get("total_pages", 1)
                ),
                total=dados.get("total_items", 0),
                data_filtro=data_filtro,
                funcionario_filtro=funcionario_filtro
            )

        flash(
            mensagem_erro(
                resposta,
                "Não foi possível listar a produção."
            ),
            "warning"
        )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API.",
            "danger"
        )

    return render_template(
        "producao.html",
        producoes=[],
        pagina=1,
        total_paginas=1,
        total=0,
        data_filtro=data_filtro,
        funcionario_filtro=funcionario_filtro
    )


# =========================================================
# CADASTRO DE PRODUCAO
# SOMENTE FUNCIONARIOS
# =========================================================

@app.route(
    "/producao/nova",
    methods=["GET", "POST"]
)
@login_required
@perfil_required("funcionario", "usuario")
def nova_producao():

    produtos_disponiveis = listar_produtos_api()

    produtos_disponiveis = [
        produto
        for produto in produtos_disponiveis
        if not produto.get("fk_id_producao")
    ]

    if request.method == "POST":

        dados = {
            "id_produto": inteiro_ou_none(
                request.form.get("id_produto")
            ),

            "data_producao": (
                request.form.get("data_producao") or ""
            ).strip(),

            "hora_inicio_rodagem": (
                request.form.get("hora_inicio_rodagem") or ""
            ).strip(),

            "data_fim_rodagem": (
                request.form.get("data_fim_rodagem") or ""
            ).strip(),

            "hora_fim_rodagem": (
                request.form.get("hora_fim_rodagem") or ""
            ).strip(),

            "material_perda": (
                request.form.get("material_perda") or ""
            ).strip(),

            "quantidade_produto": (
                request.form.get("quantidade_produto") or ""
            ).strip()
        }

        if not all(dados.values()):

            flash(
                "Selecione o produto e preencha todos os campos.",
                "danger"
            )

        else:

            try:
                resposta = chamar_api(
                    "POST",
                    "/producao",
                    dados=dados
                )

                if resposta.status_code == 401:
                    return sessao_expirada()

                if resposta.status_code == 201:

                    resp_json = dados_json(resposta)
                    novo_id = resp_json.get("id_producao")

                    arquivos = []
                    for arquivo in request.files.getlist("imagens"):
                        if arquivo and arquivo.filename:
                            arquivos.append((
                                "imagens",
                                (
                                    arquivo.filename,
                                    arquivo.stream,
                                    arquivo.mimetype or "application/octet-stream"
                                )
                            ))

                    if novo_id and arquivos:
                        resp_img = chamar_api(
                            "POST",
                            f"/producao/{novo_id}/imagens",
                            arquivos=arquivos
                        )

                        if resp_img.status_code != 201:
                            flash(
                                mensagem_erro(
                                    resp_img,
                                    "Produção salva, mas houve erro ao enviar as fotos."
                                ),
                                "warning"
                            )
                            return redirect(url_for("producao"))

                    flash(
                        "Produção cadastrada com sucesso!",
                        "success"
                    )

                    return redirect(url_for("producao"))

                flash(
                    mensagem_erro(
                        resposta,
                        "Não foi possível cadastrar a produção."
                    ),
                    "danger"
                )

            except requests.RequestException:

                flash(
                    "Não foi possível conectar à API.",
                    "danger"
                )

    return render_template(
        "producao_form.html",
        produtos=produtos_disponiveis
    )




# =========================================================
# TURNOS
# SOMENTE ADMINISTRADORES
# =========================================================

@app.route("/turnos")
@login_required
@perfil_required("admin")
def turnos():

    pagina = max(
        1,
        request.args.get("page", 1, type=int)
    )

    try:
        resposta = chamar_api(
            "GET",
            "/turno",
            parametros={"page": pagina}
        )

        if resposta.status_code == 401:
            return sessao_expirada()

        if resposta.status_code == 200:

            dados = dados_json(resposta)

            return render_template(
                "turnos.html",
                turnos=dados.get("turnos", []),
                pagina=dados.get("current_page", 1),
                total_paginas=max(
                    1,
                    dados.get("total_pages", 1)
                ),
                total=dados.get("total_items", 0)
            )

        flash(
            mensagem_erro(
                resposta,
                "Não foi possível listar os turnos."
            ),
            "warning"
        )

    except requests.RequestException:

        flash(
            "Não foi possível conectar à API.",
            "danger"
        )

    return render_template(
        "turnos.html",
        turnos=[],
        pagina=1,
        total_paginas=1,
        total=0
    )


@app.route(
    "/turnos/novo",
    methods=["GET", "POST"]
)
@login_required
@perfil_required("admin")
def novo_turno():

    equipes_disponiveis = listar_equipes_api()

    if request.method == "POST":

        id_equipe = inteiro_ou_none(
            request.form.get("fk_id_equipe")
        )

        nome_equipe = (
            request.form.get("nome_equipe") or ""
        ).strip()

        hora_inicio = (
            request.form.get("hora_inicio") or ""
        ).strip()

        hora_fim = (
            request.form.get("hora_fim") or ""
        ).strip()

        if not all((
            nome_equipe,
            hora_inicio,
            hora_fim
        )):

            flash(
                "Preencha nome da equipe, horário inicial e horário final.",
                "danger"
            )

            return render_template(
                "turno_form.html",
                equipes=equipes_disponiveis
            )

        dados = {
            "fk_id_equipe": id_equipe,
            "nome_equipe": nome_equipe,
            "hora_inicio": hora_inicio,
            "hora_fim": hora_fim
        }

        try:
            resposta = chamar_api(
                "POST",
                "/turno",
                dados=dados
            )

            if resposta.status_code == 401:
                return sessao_expirada()

            if resposta.status_code == 201:

                flash(
                    "Turno cadastrado com sucesso!",
                    "success"
                )

                return redirect(url_for("turnos"))

            flash(
                mensagem_erro(
                    resposta,
                    "Não foi possível cadastrar o turno."
                ),
                "danger"
            )

        except requests.RequestException:

            flash(
                "Não foi possível conectar à API.",
                "danger"
            )

    return render_template(
        "turno_form.html",
        equipes=equipes_disponiveis
    )


# =========================================================
# ERROS DE UPLOAD
# =========================================================

@app.errorhandler(413)
def arquivo_muito_grande(_erro):

    flash(
        "O arquivo excede o limite de 16 MB.",
        "danger"
    )

    return redirect(url_for("produtos"))


# =========================================================
# EXECUCAO
# =========================================================

if __name__ == "__main__":

    app.run(
        debug=True,
        port=5002,
        host="127.0.0.1"
    )