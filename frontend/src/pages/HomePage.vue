<script setup>
import { RouterLink } from "vue-router"

const pageCards = [
  {
    title: "Документы",
    description: "Просмотр, фильтрация, сортировка и выбор произведений для дальнейшего анализа.",
    to: "/works",
  },
  {
    title: "Тома",
    description: "Список загруженных томов, их свойства и входящие в них произведения. Опциональная загрузка PDF/DJVU.",
    to: "/volumes",
  },
  {
    title: "Загрузка XML",
    description: "Загрузка XML-файлов томов.",
    to: "/upload",
  },
  {
    title: "Результаты анализа",
    description: "История запусков анализа, таблицы результатов и построение графиков.",
    to: "/sentiment/results",
  },
]
</script>

<template>
  <main class="mx-auto max-w-7xl px-6 py-10">
    <section class="mb-8">
      <h1 class="text-3xl font-semibold text-slate-950 sm:text-4xl">
        Sentiment Analysis
      </h1>
      <p class="mt-4 max-w-3xl text-base leading-7 text-slate-600">
        Система с функционалом загрузки XML-корпуса, просмотра произведений, анализа тональности
        текстов и визуализации результатов по метаданным документов.
      </p>
    </section>

    <section class="grid gap-4 md:grid-cols-3">
      <component
        :is="card.href ? 'a' : RouterLink"
        v-for="card in pageCards"
        :key="card.title"
        :to="card.to"
        :href="card.href"
        :target="card.href ? '_blank' : undefined"
        :rel="card.href ? 'noreferrer' : undefined"
        class="flex min-h-44 cursor-pointer flex-col rounded-2xl bg-white p-5 shadow-sm ring-1 ring-slate-200 transition hover:-translate-y-0.5 hover:shadow-md"
      >
        <h2 class="text-lg font-semibold text-slate-900">
          {{ card.title }}
        </h2>
        <p class="mt-2 flex-1 text-sm leading-6 text-slate-600">
          {{ card.description }}
        </p>
      </component>
    </section>
  </main>
</template>
