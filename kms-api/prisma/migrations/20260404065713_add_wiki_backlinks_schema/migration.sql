/*
  Warnings:

  - You are about to drop the column `qdrant_id` on the `kms_chunks` table. All the data in the column will be lost.
  - Made the column `source_id` on table `kms_chunks` required. This step will fail if there are existing NULL values in that column.

*/
-- DropForeignKey
ALTER TABLE "content_chat_messages" DROP CONSTRAINT "content_chat_messages_job_id_fkey";

-- DropForeignKey
ALTER TABLE "content_chat_messages" DROP CONSTRAINT "content_chat_messages_piece_id_fkey";

-- DropForeignKey
ALTER TABLE "content_configurations" DROP CONSTRAINT "content_configurations_user_id_fkey";

-- DropForeignKey
ALTER TABLE "content_jobs" DROP CONSTRAINT "content_jobs_user_id_fkey";

-- DropForeignKey
ALTER TABLE "content_pieces" DROP CONSTRAINT "content_pieces_job_id_fkey";

-- DropForeignKey
ALTER TABLE "creator_voice_profiles" DROP CONSTRAINT "creator_voice_profiles_user_id_fkey";

-- DropForeignKey
ALTER TABLE "kms_file_tags" DROP CONSTRAINT "kms_file_tags_file_id_fkey";

-- DropForeignKey
ALTER TABLE "kms_file_tags" DROP CONSTRAINT "kms_file_tags_tag_id_fkey";

-- DropIndex
DROP INDEX "kms_chunks_search_vector_idx";

-- AlterTable
ALTER TABLE "content_chat_messages" ALTER COLUMN "id" DROP DEFAULT,
ALTER COLUMN "created_at" SET DATA TYPE TIMESTAMP(3);

-- AlterTable
ALTER TABLE "content_configurations" ALTER COLUMN "id" DROP DEFAULT,
ALTER COLUMN "created_at" SET DATA TYPE TIMESTAMP(3),
ALTER COLUMN "updated_at" DROP DEFAULT,
ALTER COLUMN "updated_at" SET DATA TYPE TIMESTAMP(3);

-- AlterTable
ALTER TABLE "content_jobs" ALTER COLUMN "id" DROP DEFAULT,
ALTER COLUMN "completed_at" SET DATA TYPE TIMESTAMP(3),
ALTER COLUMN "created_at" SET DATA TYPE TIMESTAMP(3),
ALTER COLUMN "updated_at" DROP DEFAULT,
ALTER COLUMN "updated_at" SET DATA TYPE TIMESTAMP(3);

-- AlterTable
ALTER TABLE "content_pieces" ALTER COLUMN "id" DROP DEFAULT,
ALTER COLUMN "edited_at" SET DATA TYPE TIMESTAMP(3),
ALTER COLUMN "published_at" SET DATA TYPE TIMESTAMP(3),
ALTER COLUMN "created_at" SET DATA TYPE TIMESTAMP(3),
ALTER COLUMN "updated_at" DROP DEFAULT,
ALTER COLUMN "updated_at" SET DATA TYPE TIMESTAMP(3);

-- AlterTable
ALTER TABLE "creator_voice_profiles" ALTER COLUMN "id" DROP DEFAULT,
ALTER COLUMN "created_at" SET DATA TYPE TIMESTAMP(3),
ALTER COLUMN "updated_at" DROP DEFAULT,
ALTER COLUMN "updated_at" SET DATA TYPE TIMESTAMP(3);

-- AlterTable
ALTER TABLE "kms_chunks" DROP COLUMN "qdrant_id",
ALTER COLUMN "source_id" SET NOT NULL,
ALTER COLUMN "search_vector" DROP DEFAULT;

-- AlterTable
ALTER TABLE "kms_clear_jobs" ALTER COLUMN "id" DROP DEFAULT;

-- AlterTable
ALTER TABLE "kms_files" ADD COLUMN     "wiki_source" BOOLEAN NOT NULL DEFAULT false,
ALTER COLUMN "deleted_at" SET DATA TYPE TIMESTAMP(3);

-- AlterTable
ALTER TABLE "kms_tags" ALTER COLUMN "updated_at" DROP DEFAULT;

-- AlterTable
ALTER TABLE "kms_voice_jobs" ALTER COLUMN "id" DROP DEFAULT;

-- CreateTable
CREATE TABLE "kms_workflow_jobs" (
    "id" UUID NOT NULL,
    "user_id" UUID NOT NULL,
    "url" TEXT NOT NULL,
    "status" VARCHAR(20) NOT NULL DEFAULT 'QUEUED',
    "collection_id" UUID,
    "error" TEXT,
    "result" JSONB,
    "created_at" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "kms_workflow_jobs_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "kms_backlinks" (
    "id" UUID NOT NULL,
    "source_file_id" UUID NOT NULL,
    "target_file_id" UUID NOT NULL,
    "user_id" UUID NOT NULL,
    "link_type" VARCHAR(50) NOT NULL,
    "metadata" JSONB NOT NULL DEFAULT '{}',
    "created_at" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "kms_backlinks_pkey" PRIMARY KEY ("id")
);

-- CreateTable
CREATE TABLE "kms_wiki_articles" (
    "id" UUID NOT NULL,
    "user_id" UUID NOT NULL,
    "slug" VARCHAR(512) NOT NULL,
    "topic" VARCHAR(512) NOT NULL,
    "wiki_type" VARCHAR(50) NOT NULL,
    "file_id" UUID,
    "source_file_ids" TEXT[] DEFAULT ARRAY[]::TEXT[],
    "summary" TEXT,
    "generated_at" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "stale" BOOLEAN NOT NULL DEFAULT false,
    "created_at" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "kms_wiki_articles_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "kms_workflow_jobs_user_id_idx" ON "kms_workflow_jobs"("user_id");

-- CreateIndex
CREATE INDEX "kms_workflow_jobs_status_idx" ON "kms_workflow_jobs"("status");

-- CreateIndex
CREATE INDEX "kms_backlinks_source_file_id_idx" ON "kms_backlinks"("source_file_id");

-- CreateIndex
CREATE INDEX "kms_backlinks_target_file_id_idx" ON "kms_backlinks"("target_file_id");

-- CreateIndex
CREATE INDEX "kms_backlinks_user_id_idx" ON "kms_backlinks"("user_id");

-- CreateIndex
CREATE UNIQUE INDEX "kms_backlinks_source_file_id_target_file_id_link_type_key" ON "kms_backlinks"("source_file_id", "target_file_id", "link_type");

-- CreateIndex
CREATE UNIQUE INDEX "kms_wiki_articles_file_id_key" ON "kms_wiki_articles"("file_id");

-- CreateIndex
CREATE INDEX "kms_wiki_articles_user_id_topic_idx" ON "kms_wiki_articles"("user_id", "topic");

-- CreateIndex
CREATE UNIQUE INDEX "kms_wiki_articles_user_id_slug_key" ON "kms_wiki_articles"("user_id", "slug");

-- AddForeignKey
ALTER TABLE "kms_file_tags" ADD CONSTRAINT "kms_file_tags_file_id_fkey" FOREIGN KEY ("file_id") REFERENCES "kms_files"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "kms_file_tags" ADD CONSTRAINT "kms_file_tags_tag_id_fkey" FOREIGN KEY ("tag_id") REFERENCES "kms_tags"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "content_jobs" ADD CONSTRAINT "content_jobs_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "content_pieces" ADD CONSTRAINT "content_pieces_job_id_fkey" FOREIGN KEY ("job_id") REFERENCES "content_jobs"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "content_configurations" ADD CONSTRAINT "content_configurations_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "creator_voice_profiles" ADD CONSTRAINT "creator_voice_profiles_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "content_chat_messages" ADD CONSTRAINT "content_chat_messages_job_id_fkey" FOREIGN KEY ("job_id") REFERENCES "content_jobs"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "content_chat_messages" ADD CONSTRAINT "content_chat_messages_piece_id_fkey" FOREIGN KEY ("piece_id") REFERENCES "content_pieces"("id") ON DELETE SET NULL ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "kms_backlinks" ADD CONSTRAINT "kms_backlinks_source_file_id_fkey" FOREIGN KEY ("source_file_id") REFERENCES "kms_files"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "kms_backlinks" ADD CONSTRAINT "kms_backlinks_target_file_id_fkey" FOREIGN KEY ("target_file_id") REFERENCES "kms_files"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "kms_wiki_articles" ADD CONSTRAINT "kms_wiki_articles_file_id_fkey" FOREIGN KEY ("file_id") REFERENCES "kms_files"("id") ON DELETE SET NULL ON UPDATE CASCADE;

-- RenameIndex
ALTER INDEX "content_chat_messages_job_id_created_idx" RENAME TO "content_chat_messages_job_id_created_at_idx";

-- RenameIndex
ALTER INDEX "content_jobs_user_id_created_idx" RENAME TO "content_jobs_user_id_created_at_idx";

-- RenameIndex
ALTER INDEX "content_pieces_job_id_platform_active_idx" RENAME TO "content_pieces_job_id_platform_is_active_idx";

-- RenameIndex
ALTER INDEX "content_pieces_job_platform_format_variation_uidx" RENAME TO "content_pieces_job_id_platform_format_variation_index_key";
