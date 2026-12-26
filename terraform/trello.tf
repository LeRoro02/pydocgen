# ─── Le board Trello du module est PROVISONNE comme une infrastructure ───
# Les 6 listes de la methodologie, creees par `terraform apply`.
# (Le provider Trello est communautaire : si une version de l'API casse le
#  provider, la creation manuelle equivalente est documentee dans README §Trello.)

resource "trello_board" "pydocgen" {
  key               = var.trello_key
  token             = var.trello_token
  workspace_name    = var.trello_workspace
  member_emails     = var.trello_member_emails
  workspace_members = var.trello_workspace_members

  boards = [
    {
      name = "PyDocGen — Sprint Board (module DevOps)"
      cards = [
        "📋 Backlog",
        "🎯 Sprint en cours",
        "🔧 En cours — Mohamed",
        "🔧 En cours — Amine",
        "👀 En revue (PR)",
        "✅ Terminé sprint",
        "🚀 Livré (tag vX.Y)",
      ]
    }
  ]
}
