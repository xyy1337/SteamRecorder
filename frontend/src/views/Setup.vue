<script setup>
    import { t } from '@/lib/i18n';
    import { Check } from '@lucide/vue';
    import { computed, ref } from 'vue';
    import AddTarget from '@/components/AddTarget.vue';
    import ChangePassword from '@/components/ChangePassword.vue';
    import LeetifyKey from '@/components/LeetifyKey.vue';
    import SteamKey from '@/components/SteamKey.vue';
    import { Button } from '@/components/ui/button';
    import { useStore } from '@/store';

    const base = import.meta.env.BASE_URL;
    const store = useStore();
    const skipped = ref(false);
    const steps = computed(() => [
        { title: t('换成你自己的密码'), done: !store.initialPassword, passed: skipped.value },
        { title: t('填 Steam API Key'), done: !!store.status?.key },
        { title: t('填 Leetify API Key'), done: !!store.status?.leetify_key },
        { title: t('添加要看的人'), done: !!store.targets.length }
    ]);
    const current = computed(() => steps.value.findIndex((s) => !s.done && !s.passed));
</script>

<template>
    <main class="relative mx-auto min-h-dvh w-full max-w-2xl px-5 py-10 sm:py-16">
        <div class="pointer-events-none absolute inset-0 overflow-hidden" aria-hidden="true">
            <div class="bg-primary/10 absolute -top-40 right-[-20%] size-[28rem] rounded-full blur-3xl"></div>
            <div class="bg-(--brand-2)/10 absolute top-[30%] left-[-20%] size-[24rem] rounded-full blur-3xl"></div>
        </div>
        <div class="relative">
            <div class="mb-8 flex items-center gap-4">
                <img :src="base + 'icon-160.png'" alt="" class="shadow-primary/25 size-12 rounded-2xl shadow-lg ring-1 ring-white/10" />
                <div>
                    <h1 class="text-2xl font-bold tracking-tight">{{ t('开始使用 SteamRecorder') }}</h1>
                </div>
            </div>
            <div class="bg-card/80 rounded-2xl border border-border p-5 shadow-xl shadow-black/5 backdrop-blur-xl sm:p-7">
                <ol v-if="store.loaded" class="space-y-2">
                    <li v-for="(s, i) in steps" :key="s.title" :class="['rounded-xl border p-4 transition-colors', i === current ? 'border-primary/40 bg-primary/5' : 'border-transparent']" :aria-current="i === current ? 'step' : undefined">
                        <div class="flex gap-3.5">
                            <span :class="['flex size-8 shrink-0 items-center justify-center rounded-full border text-sm font-semibold', i === current || s.done ? 'bg-primary text-primary-foreground border-primary' : 'text-muted-foreground border-border']">
                                <Check v-if="s.done" class="size-4" :aria-label="t('已完成')" /><template v-else>{{ i + 1 }}</template>
                            </span>
                            <div class="min-w-0 flex-1 pt-1">
                                <h2 :class="['text-base', i === current ? 'font-semibold' : 'text-muted-foreground']">{{ t(s.title) }}</h2>
                                <div v-if="i === current" class="mt-4">
                                    <ChangePassword v-if="i === 0"><Button type="button" variant="ghost" @click="skipped = true">{{ t('以后再改') }}</Button></ChangePassword>
                                    <SteamKey v-else-if="i === 1" />
                                    <LeetifyKey v-else-if="i === 2" />
                                    <AddTarget v-else />
                                </div>
                            </div>
                        </div>
                    </li>
                </ol>
                <p v-else-if="store.error" role="alert" class="text-destructive">{{ store.error }}</p>
            </div>
        </div>
    </main>
</template>
