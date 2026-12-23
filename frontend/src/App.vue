<script setup>
    import { t } from '@/lib/i18n';
    import { ChartColumn, House, Settings, TriangleAlert, Users } from '@lucide/vue';
    import { computed, onMounted, onUnmounted, watch } from 'vue';
    import { useRoute, useRouter } from 'vue-router';
    import FriendsBar from '@/components/FriendsBar.vue';
    import TargetSwitcher from '@/components/TargetSwitcher.vue';
    import { Toaster } from '@/components/ui/sonner';
    import { ago } from '@/lib/format';
    import { useStore } from '@/store';

    const base = import.meta.env.BASE_URL;
    const store = useStore();
    const route = useRoute();
    const router = useRouter();
    const NAV = [['/', '主页', House], ['/people', '好友', Users], ['/stats', '统计', ChartColumn], ['/settings', '设置', Settings]];

    /** 只有采集真的有问题时才提示。 */
    const problem = computed(() => {
        const s = store.status;
        if (store.error) return store.error;
        if (!s) return '';
        if (s.error) return t('采集出错：{e}', { e: s.error });
        if (s.paused_until) return t('Steam 限制了请求，采集暂停中，稍后自动恢复');
        if (s.last_poll && s.now - s.last_poll > 300) return t('采集停了，最后一次采样是 {time}', { time: ago(s.last_poll) });
        if (s.calls >= s.soft_limit) return t('今天的 Steam 请求快用完了，好友更新已放慢');
        return '';
    });

    watch(() => store.user, (ok) => ok && store.refresh(), { immediate: true });
    // 没有 Key 或目标时先走引导，完成后自动进首页
    watch(() => [store.needsSetup, store.loaded, route.name], () => {
        if (!store.user || !store.loaded || route.name === 'login') return;
        if (store.needsSetup && !['setup', 'settings'].includes(route.name)) router.replace('/setup');
        else if (!store.needsSetup && route.name === 'setup') router.replace('/');
    });
    // 当前目标只有一个页面，就是主页
    watch(() => [route.params.id, store.target?.steamid], ([id, target]) => {
        if (route.name === 'profile' && id === target) router.replace('/');
    });
    let timer;
    onMounted(() => (timer = setInterval(() => document.hidden || store.refresh(), 30000)));
    onUnmounted(() => clearInterval(timer));
</script>

<template>
    <RouterView v-if="['login', 'setup'].includes(route.name) || !store.user" />
    <div v-else class="flex min-h-dvh">
        <nav :aria-label="t('主导航')" class="bg-sidebar/90 fixed inset-x-0 bottom-0 z-30 flex border-t border-sidebar-border pb-[env(safe-area-inset-bottom)] backdrop-blur-xl md:sticky md:top-0 md:h-dvh md:w-60 md:shrink-0 md:flex-col md:gap-1 md:border-t-0 md:border-r md:px-3 md:py-4">
            <span class="hidden items-center gap-2.5 px-2 pt-1 pb-5 md:flex">
                <img :src="base + 'favicon.png'" alt="" class="size-9 rounded-xl shadow-lg shadow-primary/25 ring-1 ring-white/10" />
                <span class="text-[1.05rem] font-bold tracking-tight">SteamRecorder</span>
            </span>
            <TargetSwitcher class="mb-3 hidden md:block" />
            <RouterLink
                v-for="[to, text, icon] in NAV"
               :key="to"
               :to="to"
                class="text-muted-foreground hover:bg-sidebar-accent hover:text-sidebar-foreground flex flex-1 flex-col items-center gap-1 rounded-xl py-2 text-xs font-medium transition-colors md:flex-none md:flex-row md:gap-3 md:px-3 md:py-2.5 md:text-sm"
                exact-active-class="text-primary! font-semibold md:bg-primary/10">
                <component :is="icon" class="size-5" aria-hidden="true" />{{ t(text) }}
            </RouterLink>
            <div class="text-muted-foreground/70 mt-auto hidden px-3 pt-4 text-xs md:block">
                <span class="block">SteamRecorder</span>
            </div>
        </nav>
        <main class="min-w-0 flex-1 px-4 pt-4 pb-24 md:px-8 md:pt-6 md:pb-10">
            <div class="mx-auto max-w-5xl">
                <TargetSwitcher class="mb-4 md:hidden" />
                <p v-if="problem" role="alert" class="text-warn mb-4 flex items-center gap-2 rounded-xl border border-warn/30 bg-warn/10 px-3.5 py-2.5">
                    <TriangleAlert class="size-4 shrink-0" aria-hidden="true" />{{ problem }}
                </p>
                <RouterView :key="route.name === 'profile' ? route.params.id : route.name === 'settings' ? 'settings' : `${route.name}-${store.target?.steamid}`" />
            </div>
        </main>
        <aside :aria-label="t('好友状态')" class="bg-sidebar/60 sticky top-0 hidden h-dvh w-80 shrink-0 border-l border-sidebar-border backdrop-blur-xl lg:block"><FriendsBar /></aside>
    </div>
    <Toaster position="top-center" />
</template>
