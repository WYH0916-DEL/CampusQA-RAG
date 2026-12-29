<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    name: string
    size?: number | string
    strokeWidth?: number
  }>(),
  { size: 20, strokeWidth: 1.8 },
)

const ICON_PATHS: Record<string, string[]> = {
  chat: [
    'M20 15a2 2 0 0 1-2 2H8l-4 3V5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z',
    'M8 9h8M8 13h5',
  ],
  plus: ['M12 5v14M5 12h14'],
  clock: ['M12 21a9 9 0 1 0 0-18a9 9 0 0 0 0 18Z', 'M12 7v5l3 2'],
  bookmark: ['M6 4h12v17l-6-4l-6 4z'],
  book: ['M2 5c3-1 6-1 10 2c4-3 7-3 10-2v14c-3-1-6-1-10 2c-4-3-7-3-10-2z', 'M12 7v14'],
  user: ['M20 21a8 8 0 0 0-16 0', 'M12 12a4 4 0 1 0 0-8a4 4 0 0 0 0 8Z'],
  users: [
    'M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2',
    'M9 11a4 4 0 1 0 0-8a4 4 0 0 0 0 8Z',
    'M23 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75',
  ],
  shield: ['M12 22s8-4 8-10V5l-8-3l-8 3v7c0 6 8 10 8 10Z', 'M9 12l2 2l4-4'],
  logout: ['M10 4H5v16h5', 'M15 8l4 4l-4 4', 'M19 12H9'],
  menu: ['M4 7h16M4 12h16M4 17h16'],
  x: ['M6 6l12 12M18 6L6 18'],
  search: ['M11 19a8 8 0 1 0 0-16a8 8 0 0 0 0 16Z', 'M21 21l-4.3-4.3'],
  'chevron-right': ['M9 5l7 7l-7 7'],
  'chevron-left': ['M15 5l-7 7l7 7'],
  'chevron-down': ['M5 9l7 7l7-7'],
  'chevron-up': ['M5 15l7-7l7 7'],
  'arrow-up': ['M12 20V4M5 11l7-7 7 7'],
  'arrow-left': ['M19 12H5M11 6l-6 6l6 6'],
  'arrow-right': ['M5 12h14M13 6l6 6l-6 6'],
  'arrow-up-right': ['M7 17L17 7', 'M7 7h10v10'],
  minus: ['M5 12h14'],
  file: [
    'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z',
    'M14 2v6h6',
    'M8 13h8M8 17h6',
  ],
  upload: ['M12 16V4M7 9l5-5l5 5', 'M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2'],
  trash: ['M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5'],
  pin: ['M12 17v5M8 3h8l-1 6l3 4H6l3-4z'],
  more: ['M5 12h.01M12 12h.01M19 12h.01'],
  spark: [
    'M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z',
    'M19 16l.7 1.8l1.8.7l-1.8.7L19 21l-.7-1.8l-1.8-.7l1.8-.7z',
  ],
  send: ['M22 2L11 13M22 2l-7 20l-4-9l-9-4z'],
  stop: ['M6 6h12v12H6z'],
  copy: ['M9 9h10v12H9z', 'M5 15V3h10'],
  'thumb-up': ['M7 10v11H3V10zM7 10l4-7a2 2 0 0 1 4 1v5h4a2 2 0 0 1 2 2.4l-1.5 7A2 2 0 0 1 17.5 21H7'],
  'thumb-down': ['M17 14V3h4v11zM17 14l-4 7a2 2 0 0 1-4-1v-5H5a2 2 0 0 1-2-2.4l1.5-7A2 2 0 0 1 6.5 3H17'],
  flag: ['M5 21V4M5 4c4-3 7 3 14 0v9c-7 3-10-3-14 0'],
  external: ['M14 3h7v7M21 3l-9 9M10 5H5v14h14v-5'],
  info: ['M12 21a9 9 0 1 0 0-18a9 9 0 0 0 0 18Z', 'M12 11v6M12 7.5h.01'],
  'check-circle': ['M12 21a9 9 0 1 0 0-18a9 9 0 0 0 0 18Z', 'M8 12l3 3l5-6'],
  'alert-triangle': ['M12 3L2 21h20z', 'M12 9v5M12 18h.01'],
  'alert-circle': ['M12 21a9 9 0 1 0 0-18a9 9 0 0 0 0 18Z', 'M12 7v6M12 16.5h.01'],
  refresh: ['M20 7v5h-5M4 17v-5h5', 'M20 12a8 8 0 0 0-14-4L4 10M4 12a8 8 0 0 0 14 4l2-2'],
  sliders: ['M4 7h10M18 7h2M4 12h3M11 12h9M4 17h8M16 17h4', 'M16 5v4M8 10v4M13 15v4'],
  chart: ['M4 20V10M10 20V4M16 20v-7M22 20H2'],
  activity: ['M3 12h4l3-8l4 16l3-8h4'],
  flask: ['M9 3h6M10 3v6L4 20h16l-6-11V3', 'M7.5 15h9'],
  route: ['M5 19a2 2 0 1 0 0-4a2 2 0 0 0 0 4ZM19 9a2 2 0 1 0 0-4a2 2 0 0 0 0 4ZM7 15h4a4 4 0 0 0 4-4V9'],
  layers: ['M12 2l9 5l-9 5l-9-5zM3 12l9 5l9-5M3 17l9 5l9-5'],
  eye: ['M2 12s4-7 10-7s10 7 10 7s-4 7-10 7S2 12 2 12Z', 'M12 15a3 3 0 1 0 0-6a3 3 0 0 0 0 6Z'],
  'eye-off': ['M3 3l18 18M10.6 5.2A9.8 9.8 0 0 1 12 5c6 0 10 7 10 7a17 17 0 0 1-3.2 4.1M6.5 6.6A17 17 0 0 0 2 12s4 7 10 7a10 10 0 0 0 4.2-.9', 'M9.8 9.8a3 3 0 0 0 4.4 4.4'],
  lock: ['M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4'],
  compass: ['M12 21a9 9 0 1 0 0-18a9 9 0 0 0 0 18Z', 'M16 8l-2 6l-6 2l2-6z'],
  star: ['M12 3l2.8 5.7L21 9.7l-4.5 4.4L17.6 21L12 18L6.4 21l1.1-6.9L3 9.7l6.2-1z'],
  folder: ['M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z'],
  settings: [
    'M12 15a3 3 0 1 0 0-6a3 3 0 0 0 0 6Z',
    'M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1l-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3a1.7 1.7 0 0 0-1 1.6v.2h-4v-.2a1.7 1.7 0 0 0-1-1.6a1.7 1.7 0 0 0-1.9.3l-.1.1L4.2 17l.1-.1a1.7 1.7 0 0 0 .3-1.9a1.7 1.7 0 0 0-1.6-1H3v-4h.2a1.7 1.7 0 0 0 1.6-1a1.7 1.7 0 0 0-.3-1.9L4.4 7l2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3a1.7 1.7 0 0 0 1-1.6V3h4v.2a1.7 1.7 0 0 0 1 1.6a1.7 1.7 0 0 0 1.9-.3l.1-.1L19.6 7l-.1.1a1.7 1.7 0 0 0-.3 1.9a1.7 1.7 0 0 0 1.6 1h.2v4h-.2a1.7 1.7 0 0 0-1.4 1z',
  ],
  edit: ['M4 20h4l11-11l-4-4L4 16zM14 5l4 4'],
  download: ['M12 3v12M7 10l5 5l5-5M4 21h16'],
  'zoom-in': ['M11 19a8 8 0 1 0 0-16a8 8 0 0 0 0 16Z', 'M21 21l-4.3-4.3M11 8v6M8 11h6'],
  'zoom-out': ['M11 19a8 8 0 1 0 0-16a8 8 0 0 0 0 16Z', 'M21 21l-4.3-4.3M8 11h6'],
  link: ['M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1.5 1.5M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1.5-1.5'],
  help: ['M12 21a9 9 0 1 0 0-18a9 9 0 0 0 0 18Z', 'M9.5 9a2.5 2.5 0 1 1 4 2c-1 .7-1.5 1.2-1.5 2.5M12 17.5h.01'],
  check: ['M5 12l4 4l10-10'],
  calendar: ['M4 6h16v15H4zM4 10h16M8 3v4M16 3v4'],
  filter: ['M3 5h18l-7 8v5l-4 2v-7z'],
  dot: ['M12 13a1 1 0 1 0 0-2a1 1 0 0 0 0 2Z'],
  bell: ['M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9', 'M10 21h4'],
}

const paths = computed(() => ICON_PATHS[props.name] ?? ICON_PATHS.info ?? ['M12 12h.01'])
const dimension = computed(() => (typeof props.size === 'number' ? `${props.size}px` : props.size))
</script>

<template>
  <svg
    :width="dimension"
    :height="dimension"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    :stroke-width="strokeWidth"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"
  >
    <path v-for="(d, index) in paths" :key="index" :d="d" />
  </svg>
</template>
