-- ============================================================================
-- شەدايى تۈركىستان — n8n ئاپتوماتىك خەۋەر تەرجىمە سىستېمىسى ساندان جەدۋەللىرى
-- (ئىختىيارىي: Supabase ئىشلەتمىسىڭىزمۇ سىستېما ئىچكى ساقلىغۇچتا ئاپتوماتىك ئىشلەيدۇ؛
--  ھەقسىز بۇلۇت مۇلازىمېتىرىدا مەڭگۈلۈك ساقلاش ئۈچۈن Supabase SQL Editor دا Run قىلىڭ)
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.translator_sources (
    id BIGSERIAL PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    name TEXT,
    source_type TEXT NOT NULL DEFAULT 'auto' CHECK (source_type IN ('auto', 'rss', 'html')),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    last_checked_at TIMESTAMPTZ,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ئاساسلىق مەنبەلەرنى ئاپتوماتىك كىرگۈزۈش
INSERT INTO public.translator_sources (url, name, source_type, is_active) VALUES
    ('https://www.rfa.org/uyghur/', 'RFA Uyghur (ئەركىن ئاسىيا رادىئوسى)', 'auto', TRUE),
    ('https://www.istiqlalhaber.com/', 'Istiqlal Haber (ئىستىقلال خەۋەرلىرى)', 'auto', TRUE),
    ('https://turkistanpress.com/ar/', 'Turkistan Press (عربي)', 'auto', TRUE)
ON CONFLICT (url) DO NOTHING;

CREATE TABLE IF NOT EXISTS public.translator_processed_news (
    id BIGSERIAL PRIMARY KEY,
    url_hash TEXT NOT NULL UNIQUE,
    source_url TEXT NOT NULL,
    source_id BIGINT REFERENCES public.translator_sources(id) ON DELETE SET NULL,
    original_title TEXT,
    original_text TEXT,
    media_type TEXT NOT NULL DEFAULT 'text' CHECK (media_type IN ('video', 'album', 'photo', 'text')),
    media_urls JSONB NOT NULL DEFAULT '{}'::JSONB,
    translations JSONB NOT NULL DEFAULT '{}'::JSONB,
    ai_provider TEXT,
    status TEXT NOT NULL DEFAULT 'published' CHECK (status IN ('published', 'pending_review', 'rejected', 'failed')),
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_translator_processed_created_at
    ON public.translator_processed_news (created_at DESC);

CREATE TABLE IF NOT EXISTS public.translator_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO public.translator_settings (key, value) VALUES
    ('publish_mode', 'auto'),
    ('is_paused', 'false'),
    ('max_items_per_run', '5'),
    ('preferred_ai', 'gemini'),
    ('archive_per_day', '2'),
    ('channel_fa', '@shadayi_turkistan'),
    ('channel_ps', '@shadayi_turkistan'),
    ('channel_ur', '@shadayi_turkistan')
ON CONFLICT (key) DO NOTHING;

ALTER TABLE public.translator_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.translator_processed_news ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.translator_settings ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.translator_sources FROM anon, authenticated;
REVOKE ALL ON public.translator_processed_news FROM anon, authenticated;
REVOKE ALL ON public.translator_settings FROM anon, authenticated;
