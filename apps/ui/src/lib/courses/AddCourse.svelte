<script lang="ts">
  import CopyField from "#lib/components/CopyField.svelte";
  import ImportCourse from "#lib/courses/ImportCourse.svelte";

  let { onqueued }: { onqueued?: (name: string) => void } = $props();
</script>

<div class="flex flex-col gap-4 text-sm">
  <section class="flex flex-col gap-2">
    <h2 class="font-semibold">From a folder</h2>
    <p class="text-muted-foreground">
      Run this in a terminal. It reads the files in the folder and adds them as a course.
    </p>
    <CopyField text="groundly index <name> <folder>" label="Command to add a course" />
  </section>
  <section class="flex flex-col gap-2">
    <h2 class="font-semibold">Import a course</h2>
    <ImportCourse {onqueued} />
  </section>
</div>
