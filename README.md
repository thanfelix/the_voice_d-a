# The Voice da Firma — Karaokê 🎤📊

Plataforma **The Voice da Firma** para cadastrar cantores e votar de forma qualitativa, com conversão automática em pontos e ranking ao vivo.

## Sistema de Pontuação Qualitativa

Para cada cantor(a), cada pessoa única pode registrar **1 voto** (podendo atualizar sua escolha):

- 🌟 **Um talento !!** → `+5 pontos`
- 🎸 **Com um violão, passa !** → `+3 pontos`
- 🍅 **Jogaria um tomate** → `+1 ponto`

## Contas de Jurado

Cada jurado cria uma conta com nome e senha. Os nomes de conta não diferenciam maiúsculas de minúsculas, e a senha precisa ter pelo menos 8 caracteres. A senha é armazenada como hash; a autenticação usa um cookie `HttpOnly` de sessão do navegador, sem salvar a senha ou o token de sessão no `localStorage`.

O cookie é removido quando a sessão do navegador termina e a sessão do servidor expira após 30 dias. Não há recuperação de senha. Contas impedem que o mesmo login vote mais de uma vez em cada cantor, mas não confirmam a identidade real da pessoa nem impedem que alguém crie várias contas.

---

## Rodar Localmente

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn api.index:app --reload --port 8000
```

Acesse: [http://localhost:8000](http://localhost:8000)

Localmente, os dados são salvos automaticamente no arquivo `karaoke.db` (SQLite).
Na Vercel, o cookie de autenticação é marcado como `Secure` automaticamente. Em outros serviços com HTTPS, configure `COOKIE_SECURE=true`.

---

## Subir na Vercel (Domínio Público)

1. Faça push deste repositório para o **GitHub** (ou GitLab/Bitbucket).
2. Acesse [vercel.com](https://vercel.com) e importe o repositório (**Import Project**).
3. Na aba **Storage** do projeto na Vercel, adicione um banco **Postgres** (ex: **Neon** ou **Supabase** pelo Marketplace gratuito da Vercel) — isso cria automaticamente a variável de ambiente `DATABASE_URL` / `POSTGRES_URL`.
   > ⚠️ **Importante:** Na Vercel, funções serverless são efêmeras, então configurar `DATABASE_URL` é essencial para que os cantores e votos não sejam perdidos entre requisições.
4. Clique em **Deploy**. A Vercel vai gerar sua URL pública `https://seu-projeto.vercel.app` (e você pode adicionar um domínio customizado em **Settings → Domains**).
