# Profile keys: what the chat (dialog33) reads and what the AI model page writes (aiprofile2, 27 Dec)
# key | type | who reads it
ai.profile | weak/middle/strong | chat: DialogWay.profile()
ai.turn_seconds | int, 0 = as the profile says, else 5-600 | chat
ai.model_seconds | int, 0 = as the profile says, else 5-600 | chat
ai.out_tokens | int, 0 = as the profile says, else 64-512 | chat
answer.dialog_profiles.<p>.turn_seconds/model_seconds/out_tokens/calls/reads_first | preset | chat (page shows only)
answer.dialog_list_tokens | int | chat (page shows only)
answer.dialog_rounds | int | chat (page shows only)
answer.dialog_way | on/off | chat switch; the page says "used by the new chat" only when on
ai.profile_middle_memory_gb, ai.profile_strong_memory_gb, ai.profile_strong_processors, ai.profile_middle_model_mb,
ai.profile_strong_model_mb | int | the AI model page only (recommendation)
# Admin values are read with ai_path.admin_choice(service, "<name without ai.>"); presets with engine_setting("answer", ...).
# The earlier 30 keys ai.profile_*.profiles.* are gone: nothing read them.
