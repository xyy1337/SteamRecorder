import { t } from './i18n';

/** CS2 比赛记录相关的名称转换（数据来自 Leetify）。 */
export const MAPS = {
    de_dust2: 'Dust II', de_mirage: 'Mirage', de_inferno: 'Inferno', de_nuke: 'Nuke', de_overpass: 'Overpass',
    de_ancient: 'Ancient', de_anubis: 'Anubis', de_train: 'Train', de_vertigo: 'Vertigo', de_cache: 'Cache',
    de_cbble: 'Cobblestone', de_dust: 'Dust', de_stmarc: 'St. Marc', de_shorttrain: 'Shorttrain', de_aztec: 'Aztec',
    de_office: 'Office', cs_office: 'Office', de_italy: 'Italy', de_lake: 'Lake', de_safehouse: 'Safehouse',
    de_bank: 'Bank', de_sugarcane: 'Sugarcane', ar_shoots: 'Shoots', ar_baggage: 'Baggage', ar_monastery: 'Monastery'
};

export const mapName = (id) => MAPS[id] ?? String(id ?? '').replace(/^(de|cs|ar|dz|gd)_/, '').replace(/^./, (c) => c.toUpperCase());

export const SOURCES = { matchmaking: '匹配', matchmaking_competitive: '竞技模式', matchmaking_premier: '优先模式', matchmaking_wingman: '搭档模式', faceit: 'FACEIT', renown: 'Renown', perfect_world_arena: '完美平台', esea: 'ESEA' };
export const sourceName = (id, rankType) => {
    if (id === 'matchmaking' && rankType === 11) return '优先模式';
    return SOURCES[id] ?? id ?? '';
};

export const OUTCOMES = { win: '胜', loss: '负', tie: '平' };
export const outcomeName = (id) => OUTCOMES[id] ?? id ?? '';

/** 0–1 的比例转成百分比文字；已经是百分数就原样保留。 */
export const ratio = (v, digits = 1) => (v == null ? '—' : `${(Math.abs(v) <= 1 ? v * 100 : v).toFixed(digits)}%`);

const RANK_ICON = 'https://leetify.com/assets/images/rank-icons';

/** CS2 优先模式（Premier）官方分段颜色。 */
export function premierTier(rank) {
    const r = Number(rank);
    if (r >= 30000) return { bg: '#4c3900', accent: '#ffd800', fg: '#ffd800' };
    if (r >= 25000) return { bg: '#560b0c', accent: '#ec4a49', fg: '#ffffff' };
    if (r >= 20000) return { bg: '#59005d', accent: '#e314f1', fg: '#ffffff' };
    if (r >= 15000) return { bg: '#402156', accent: '#be6bfe', fg: '#ffffff' };
    if (r >= 10000) return { bg: '#212a5a', accent: '#687dea', fg: '#ffffff' };
    if (r >= 5000) return { bg: '#2d4355', accent: '#89bce7', fg: '#ffffff' };
    return { bg: '#3a424b', accent: '#b9c8d8', fg: '#ffffff' };
}
const PWA_GRADES = [[1000, 'D'], [1150, 'C'], [1300, 'C+'], [1450, 'C++'], [1600, 'B'], [1750, 'B+'], [1900, 'B++'], [2050, 'A'], [2200, 'A+'], [2400, 'A++']];

/** 完美平台的 ELO 换算成段位字母和图标名（规则同 Leetify）。 */
export function pwaRank(score) {
    if (score == null || score <= 0) return { grade: '未定级', icon: 'none' };
    if (score >= 2401) {
        const stars = score - 2401;
        const tier = stars >= 50 ? 'diamond' : stars >= 25 ? 'gold' : stars >= 10 ? 'silver' : 'brass';
        return { grade: stars ? `S (${stars}★)` : 'S', icon: `s_${tier}` };
    }
    const hit = PWA_GRADES.find(([max]) => score <= max);
    return hit ? { grade: hit[1], icon: hit[1].replace(/\+/g, '1') } : null;
}

/** 每场比赛的段位：{ src, title } 或 { text, title }（Premier 数字徽章），没有数据时返回 null。 */
export function rankInfo(m) {
    if (m.rank == null) return null;
    const source = m.data_source;
    const rank = Number(m.rank);
    if (source === 'perfect_world_arena') {
        const r = pwaRank(rank);
        if (!r) return null;
        const title = rank <= 0 ? `${t('完美平台')} ${t('未定级')}` : `${t('完美平台')} ${r.grade} · ${rank.toLocaleString()}`;
        return { src: `${RANK_ICON}/perfect_world_arena${r.icon}.png`, title };
    }
    if (source === 'faceit') return { src: `${RANK_ICON}/faceit${rank}.svg`, title: `FACEIT ${rank}` };
    if (source === 'matchmaking_wingman') return { src: `${RANK_ICON}/matchmaking_wingman${rank}.png`, title: `Wingman ${rank}` };
    if (source === 'matchmaking_competitive') return { src: `${RANK_ICON}/matchmaking${rank}.png`, title: `${t('竞技模式')} ${rank}` };
    if (source === 'matchmaking' || source === 'matchmaking_premier') {
        const tier = premierTier(rank);
        return { text: rank.toLocaleString(), title: `Premier ${rank.toLocaleString()}`, ...tier };
    }
    return null;
}
