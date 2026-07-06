<script setup>
import { RouterLink } from "vue-router"
</script>

<template>
  <header class="border-b border-slate-200 bg-white">
    <div class="mx-auto flex min-h-14 max-w-7xl flex-wrap items-center justify-between gap-3 px-6 py-2">
      <RouterLink
        to="/"
        class="text-base font-semibold text-slate-900 hover:text-slate-600"
      >
        Sentiment Analysis
      </RouterLink>

      <nav class="flex flex-wrap items-center gap-2 text-sm">
        <RouterLink
          to="/works"
          class="rounded-lg px-3 py-2 font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900"
          active-class="bg-slate-900 text-white hover:bg-slate-900 hover:text-white"
        >
          Документы
        </RouterLink>
        <RouterLink
          to="/volumes"
          class="rounded-lg px-3 py-2 font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900"
          active-class="bg-slate-900 text-white hover:bg-slate-900 hover:text-white"
        >
          Тома
        </RouterLink>
        <RouterLink
          to="/upload"
          class="rounded-lg px-3 py-2 font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900"
          active-class="bg-slate-900 text-white hover:bg-slate-900 hover:text-white"
        >
          Загрузка XML
        </RouterLink>
        <RouterLink
          to="/sentiment/results"
          class="rounded-lg px-3 py-2 font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900"
          active-class="bg-slate-900 text-white hover:bg-slate-900 hover:text-white"
        >
          Результаты
        </RouterLink>
      </nav>
    </div>
  </header>
</template>
