/** CS2 比赛记录相关的名称转换（数据来自 Leetify）。 */
export const MAPS = {
    de_dust2: 'Dust II', de_mirage: 'Mirage', de_inferno: 'Inferno', de_nuke: 'Nuke', de_overpass: 'Overpass',
    de_ancient: 'Ancient', de_anubis: 'Anubis', de_train: 'Train', de_vertigo: 'Vertigo', de_cache: 'Cache',
    de_cbble: 'Cobblestone', de_dust: 'Dust', de_stmarc: 'St. Marc', de_shorttrain: 'Shorttrain', de_aztec: 'Aztec',
    de_office: 'Office', cs_office: 'Office', de_italy: 'Italy', de_lake: 'Lake', de_safehouse: 'Safehouse',
    de_bank: 'Bank', de_sugarcane: 'Sugarcane', ar_shoots: 'Shoots', ar_baggage: 'Baggage', ar_monastery: 'Monastery'
};

export const mapName = (id) => MAPS[id] ?? String(id ?? '').replace(/^(de|cs|ar|dz|gd)_/, '').replace(/^./, (c) => c.toUpperCase());

export const SOURCES = { matchmaking: '匹配', matchmaking_competitive: '竞技模式', matchmaking_premier: '优先模式', faceit: 'FACEIT', renown: 'Renown', perfect_world_arena: '完美平台', esea: 'ESEA' };
export const sourceName = (id) => SOURCES[id] ?? id ?? '';

export const OUTCOMES = { win: '胜', loss: '负', tie: '平' };
export const outcomeName = (id) => OUTCOMES[id] ?? id ?? '';

/** 0–1 的比例转成百分比文字；已经是百分数就原样保留。 */
export const ratio = (v, digits = 1) => (v == null ? '—' : `${(Math.abs(v) <= 1 ? v * 100 : v).toFixed(digits)}%`);
