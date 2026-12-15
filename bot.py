import os
import sqlite3
from datetime import datetime
from pathlib import Path
from jinja2 import Environment, FileSystemLoader
from weasyprint import HTML
from telegram import Update, ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ConversationHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# --- CONFIGURATION VIA VARIABLES D'ENVIRONNEMENT ---
BOT_TOKEN = os.environ["BOT_TOKEN"]
WEBHOOK_URL = os.environ["WEBHOOK_URL"]  # Ex: https://votre-service.onrender.com
PORT = int(os.environ.get("PORT", "10000"))

_raw_auth = os.environ.get("AUTHORIZED_USERS", "")
AUTHORIZED_USERS = {int(x.strip()) for x in _raw_auth.split(",") if x.strip().isdigit()}

STRUCTURE_DEFAUT = os.environ.get("STRUCTURE_DEFAUT", "Centre Médical")
VILLE_DEFAUT = os.environ.get("VILLE_DEFAUT", "Kolwezi")

TMP_DIR = Path("/tmp/attestations_tmp")
TMP_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path("/tmp/attestations.db")

(
    PATIENT_NOM,
    PATIENT_NAISSANCE,
    MOTIF,
    DUREE,
    PRATICIEN,
    CONFIRMATION,
) = range(6)


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS attestations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                numero_suivi TEXT UNIQUE,
                date_emission TEXT,
                patient_nom TEXT,
                patient_naissance TEXT,
                motif TEXT,
                duree TEXT,
                praticien TEXT,
                cree_par_id INTEGER
            )
            """
        )


def generer_numero_suivi() -> str:
    annee = datetime.now().year
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute("SELECT COUNT(*) FROM attestations")
        total = cur.fetchone()[0] + 1
    return f"ATT-{annee}-{total:04d}"


def creer_pdf(donnees: dict) -> Path:
    env = Environment(loader=FileSystemLoader("."))
    template = env.get_template("template.html")
    html_rendu = template.render(**donnees)
    nom_fichier = TMP_DIR / f"{donnees['numero_suivi']}_{donnees['patient_nom'].replace(' ', '_')}.pdf"
    HTML(string=html_rendu).write_pdf(str(nom_fichier))
    return nom_fichier


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if AUTHORIZED_USERS and user_id not in AUTHORIZED_USERS:
        await update.message.reply_text(
            f"Accès refusé. Votre ID Telegram ({user_id}) n'est pas autorisé."
        )
        return ConversationHandler.END

    await update.message.reply_text(
        "Nouvelle attestation médicale (tapez /annuler pour arrêter).\n\n"
        "1/5 — Nom complet du patient :"
    )
    return PATIENT_NOM


async def step_nom(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["patient_nom"] = update.message.text.strip()
    await update.message.reply_text("2/5 — Date de naissance ou âge du patient :")
    return PATIENT_NAISSANCE


async def step_naissance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["patient_naissance"] = update.message.text.strip()
    await update.message.reply_text("3/5 — Motif ou objet de l'attestation :")
    return MOTIF


async def step_motif(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["motif"] = update.message.text.strip()
    await update.message.reply_text("4/5 — Durée ou période concernée (ou 'Néant') :")
    return DUREE


async def step_duree(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["duree"] = update.message.text.strip()
    await update.message.reply_text("5/5 — Nom et titre du praticien signataire :")
    return PRATICIEN


async def step_praticien(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["praticien"] = update.message.text.strip()
    d = context.user_data

    recap = (
        "Vérifiez les informations avant génération :\n\n"
        f"• Patient : {d['patient_nom']} ({d['patient_naissance']})\n"
        f"• Motif : {d['motif']}\n"
        f"• Durée : {d['duree']}\n"
        f"• Praticien : {d['praticien']}\n\n"
        "Confirmez-vous la création du PDF ?"
    )
    clavier = ReplyKeyboardMarkup(
        [["Oui, générer", "Non, annuler"]],
        one_time_keyboard=True,
        resize_keyboard=True,
    )
    await update.message.reply_text(recap, reply_markup=clavier)
    return CONFIRMATION


async def step_confirmation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    choix = update.message.text.strip().lower()
    if not choix.startswith("oui"):
        await update.message.reply_text("Création annulée.", reply_markup=ReplyKeyboardRemove())
        context.user_data.clear()
        return ConversationHandler.END

    d = context.user_data
    numero = generer_numero_suivi()
    date_jour = datetime.now().strftime("%d/%m/%Y")

    donnees_doc = {
        "structure": STRUCTURE_DEFAUT,
        "ville": VILLE_DEFAUT,
        "numero_suivi": numero,
        "date_emission": date_jour,
        "patient_nom": d["patient_nom"],
        "patient_naissance": d["patient_naissance"],
        "motif": d["motif"],
        "duree": d["duree"],
        "praticien": d["praticien"],
    }

    await update.message.reply_text("Génération du PDF en cours...", reply_markup=ReplyKeyboardRemove())
    chemin_pdf = creer_pdf(donnees_doc)

    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                """
                INSERT INTO attestations (
                    numero_suivi, date_emission, patient_nom, patient_naissance,
                    motif, duree, praticien, cree_par_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    numero,
                    date_jour,
                    d["patient_nom"],
                    d["patient_naissance"],
                    d["motif"],
                    d["duree"],
                    d["praticien"],
                    update.effective_user.id,
                ),
            )

        with open(chemin_pdf, "rb") as doc:
            await update.message.reply_document(
                document=doc,
                filename=chemin_pdf.name,
                caption=f"Attestation {numero} générée. Le fichier temporaire va être supprimé du serveur.",
            )
    finally:
        if chemin_pdf.exists():
            chemin_pdf.unlink()
        context.user_data.clear()

    return ConversationHandler.END


async def annuler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("Opération annulée.", reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END


def main():
    init_db()
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    conv = ConversationHandler(
        entry_points=[CommandHandler("start", start), CommandHandler("attestation", start)],
        states={
            PATIENT_NOM: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_nom)],
            PATIENT_NAISSANCE: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_naissance)],
            MOTIF: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_motif)],
            DUREE: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_duree)],
            PRATICIEN: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_praticien)],
            CONFIRMATION: [MessageHandler(filters.TEXT & ~filters.COMMAND, step_confirmation)],
        },
        fallbacks=[CommandHandler("annuler", annuler)],
    )

    app.add_handler(conv)

    webhook_path = f"webhook/{BOT_TOKEN}"
    full_webhook_url = f"{WEBHOOK_URL.rstrip('/')}/{webhook_path}"

    app.run_webhook(
        listen="0.0.0.0",
        port=PORT,
        url_path=webhook_path,
        webhook_url=full_webhook_url,
    )


if __name__ == "__main__":
    main()
