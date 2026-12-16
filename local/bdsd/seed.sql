-- Seed de demonstracao (somente ambiente local de avaliacao).
-- Cria 1 empresa (compradora), 1 categoria e 1 produto ATIVO,
-- para permitir criar demandas no Swagger.

INSERT INTO public.empresa (id, razao_social, cnpj, email, senha_hash) VALUES
  ('11111111-1111-1111-1111-111111111111', 'Empresa Demonstracao',
   '00000000000000', 'demo@demo.local', 'x')
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.categoria_produto (id, nome, ativa) VALUES
  ('33333333-3333-3333-3333-333333333333', 'Demonstracao', TRUE)
ON CONFLICT (id) DO NOTHING;

INSERT INTO public.produto (id, categoria_id, nome, unidade_medida, ativo) VALUES
  ('22222222-2222-2222-2222-222222222222', '33333333-3333-3333-3333-333333333333',
   'Produto de demonstracao', 'UNIDADE', TRUE)
ON CONFLICT (id) DO NOTHING;
