<script setup>
    import { onMounted, ref } from 'vue';
    import { toast } from 'vue-sonner';
    import { Button } from '@/components/ui/button';
    import { Input } from '@/components/ui/input';
    import { api } from '@/lib/api';
    import { t } from '@/lib/i18n';

    const data = ref(null);
    const token = ref('');
    const saving = ref(false);
    const toggles = [
        ['enabled', '启用通知'],
        ['online', '上线'],
        ['games', '开始或切换游戏'],
        ['cs2', '新的 CS2 比赛'],
        ['hidden', '推断的离线游玩'],
        ['friends', '好友变化'],
        ['bans', '封禁变化'],
        ['daily', '每日报告']
    ];

    async function load() {
        data.value = await api('/discord');
    }
    onMounted(() => load().catch((err) => toast.error(err.message)));

    async function save() {
        saving.value = true;
        try {
            const body = { ...data.value };
            if (token.value.trim()) body.token = token.value.trim();
            data.value = await api('/discord', { method: 'PUT', body });
            token.value = '';
            toast.success(t('Discord 设置已保存'));
        } catch (err) {
            toast.error(err.message);
        } finally {
            saving.value = false;
        }
    }
    async function test() {
        try {
            const res = await api('/discord/test', { method: 'POST' });
            toast.success(t('测试消息已发送给 {n} 位已登录用户', { n: res.sent }));
        } catch (err) {
            toast.error(err.message);
        }
    }
</script>

<template>
    <section v-if="data">
        <h2 class="mb-3 text-base font-semibold">Discord</h2>
        <p class="text-muted-foreground mb-3">{{ t('使用前需要先在 Discord 里用 /login 输入和网页一样的密码。通知只会私信已登录的用户。') }}</p>
        <p class="mb-3"><a :href="data.invite" class="underline" target="_blank" rel="noreferrer">{{ t('邀请机器人') }}</a></p>
        <p class="mb-3">{{ data.configured ? (data.connected ? t('机器人已连接') : t('已配置 Token，重启后连接')) : t('还没有配置 Bot Token') }}</p>
        <label v-if="!data.token_from_env" class="mb-3 block">
            <span class="text-muted-foreground mb-1 block text-sm">{{ t('Bot Token') }}</span>
            <Input v-model="token" type="password" autocomplete="off" :placeholder="data.configured ? t('留空则不更改') : ''" />
        </label>
        <p v-else class="text-muted-foreground mb-3">{{ t('Token 写在服务器的 .env 里。') }}</p>
        <div class="mb-3 grid gap-2 sm:grid-cols-2">
            <label v-for="[key, label] in toggles" :key="key" class="flex items-center gap-2">
                <input v-model="data[key]" type="checkbox" />
                <span>{{ t(label) }}</span>
            </label>
        </div>
        <div class="mb-3 flex flex-wrap gap-3">
            <label>{{ t('每日报告时间') }} <Input v-model.number="data.daily_hour" type="number" min="0" max="23" class="ml-2 w-20" /></label>
            <label>{{ t('安静时段开始') }} <Input v-model="data.quiet_start" type="time" class="ml-2 w-32" /></label>
            <label>{{ t('安静时段结束') }} <Input v-model="data.quiet_end" type="time" class="ml-2 w-32" /></label>
            <label>{{ t('时区') }} <Input v-model="data.timezone" class="ml-2 w-48" /></label>
        </div>
        <p v-if="data.friends?.length" class="text-muted-foreground mb-3">{{ t('已单独订阅的好友') }}：{{ data.friends.map((f) => f.name || f.steamid).join('、') }}</p>
        <div class="flex gap-2">
            <Button size="sm" :disabled="saving" @click="save">{{ t('保存') }}</Button>
            <Button size="sm" variant="outline" @click="test">{{ t('发送测试消息') }}</Button>
        </div>
    </section>
</template>
