<script lang="ts">
  import CopyField from "#lib/components/CopyField.svelte";
</script>

<div class="flex flex-col gap-2 text-sm">
  <p class="text-muted-foreground">
    Run this in a terminal. It reads the files in the folder and adds them as a course.
  </p>
  <CopyField text="groundly index <name> <folder>" label="Command to add a course" />
</div>
