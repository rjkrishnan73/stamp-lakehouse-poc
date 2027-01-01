CREATE USER IF NOT EXISTS 'poc_user'@'%' IDENTIFIED BY 'PocPass123!';
CREATE USER IF NOT EXISTS 'poc_user'@'localhost' IDENTIFIED BY 'PocPass123!';
GRANT ALL PRIVILEGES ON stamp_collection_db.* TO 'poc_user'@'%';
GRANT ALL PRIVILEGES ON stamp_collection_db.* TO 'poc_user'@'localhost';
FLUSH PRIVILEGES;
/*M!999999\- enable the sandbox mode */ 
-- MariaDB dump 10.19-11.8.6-MariaDB, for debian-linux-gnu (x86_64)
--
-- Host: localhost    Database: stamp_collection_db
-- ------------------------------------------------------
-- Server version	11.8.6-MariaDB-5ubuntu0.1 from Ubuntu

/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
/*!40101 SET @OLD_CHARACTER_SET_RESULTS=@@CHARACTER_SET_RESULTS */;
/*!40101 SET @OLD_COLLATION_CONNECTION=@@COLLATION_CONNECTION */;
/*!40101 SET NAMES utf8mb4 */;
/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;
/*!40103 SET TIME_ZONE='+00:00' */;
/*!40014 SET @OLD_UNIQUE_CHECKS=@@UNIQUE_CHECKS, UNIQUE_CHECKS=0 */;
/*!40014 SET @OLD_FOREIGN_KEY_CHECKS=@@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS=0 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
/*M!100616 SET @OLD_NOTE_VERBOSITY=@@NOTE_VERBOSITY, NOTE_VERBOSITY=0 */;

--
-- Current Database: `stamp_collection_db`
--

CREATE DATABASE /*!32312 IF NOT EXISTS*/ `stamp_collection_db` /*!40100 DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci */;

USE `stamp_collection_db`;

--
-- Table structure for table `album_pages`
--

DROP TABLE IF EXISTS `album_pages`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `album_pages` (
  `page_id` int(11) NOT NULL AUTO_INCREMENT,
  `album_id` int(11) NOT NULL,
  `page_number` int(11) NOT NULL,
  `full_page_image_path` varchar(255) NOT NULL,
  PRIMARY KEY (`page_id`),
  UNIQUE KEY `uq_album_page` (`album_id`,`page_number`),
  CONSTRAINT `fk_ap_album` FOREIGN KEY (`album_id`) REFERENCES `albums` (`album_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `albums`
--

DROP TABLE IF EXISTS `albums`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `albums` (
  `album_id` int(11) NOT NULL AUTO_INCREMENT,
  `album_name` varchar(150) NOT NULL,
  PRIMARY KEY (`album_id`),
  UNIQUE KEY `album_name` (`album_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `countries`
--

DROP TABLE IF EXISTS `countries`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `countries` (
  `country_id` int(11) NOT NULL AUTO_INCREMENT,
  `country_name` varchar(120) NOT NULL,
  PRIMARY KEY (`country_id`),
  UNIQUE KEY `country_name` (`country_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `issue_themes`
--

DROP TABLE IF EXISTS `issue_themes`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `issue_themes` (
  `issue_id` int(11) NOT NULL,
  `theme_id` int(11) NOT NULL,
  PRIMARY KEY (`issue_id`,`theme_id`),
  KEY `fk_it_theme` (`theme_id`),
  CONSTRAINT `fk_it_issue` FOREIGN KEY (`issue_id`) REFERENCES `stamp_issues` (`issue_id`) ON DELETE CASCADE,
  CONSTRAINT `fk_it_theme` FOREIGN KEY (`theme_id`) REFERENCES `themes` (`theme_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `stamp_copies`
--

DROP TABLE IF EXISTS `stamp_copies`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `stamp_copies` (
  `copy_id` int(11) NOT NULL AUTO_INCREMENT,
  `issue_id` int(11) NOT NULL,
  `album_id` int(11) NOT NULL,
  `page_number` int(11) DEFAULT 1,
  `row_slot` varchar(32) DEFAULT NULL,
  `gum_condition` varchar(64) DEFAULT NULL,
  `cancellation_status` varchar(64) DEFAULT NULL,
  `postmark_date` varchar(64) DEFAULT NULL,
  `postmark_office` varchar(120) DEFAULT NULL,
  `valuation_override_inr` decimal(12,2) DEFAULT NULL,
  `created_at` timestamp NULL DEFAULT current_timestamp(),
  PRIMARY KEY (`copy_id`),
  KEY `fk_sc_issue` (`issue_id`),
  KEY `fk_sc_album` (`album_id`),
  CONSTRAINT `fk_sc_album` FOREIGN KEY (`album_id`) REFERENCES `albums` (`album_id`) ON DELETE CASCADE,
  CONSTRAINT `fk_sc_issue` FOREIGN KEY (`issue_id`) REFERENCES `stamp_issues` (`issue_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `stamp_images`
--

DROP TABLE IF EXISTS `stamp_images`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `stamp_images` (
  `image_id` int(11) NOT NULL AUTO_INCREMENT,
  `copy_id` int(11) NOT NULL,
  `page_id` int(11) DEFAULT NULL,
  `image_path` varchar(255) NOT NULL,
  `crop_coords` varchar(128) DEFAULT NULL,
  `sha256_hash` varchar(64) DEFAULT NULL,
  `perceptual_hash` varchar(64) DEFAULT NULL,
  PRIMARY KEY (`image_id`),
  KEY `idx_phash` (`perceptual_hash`),
  KEY `fk_img_copy` (`copy_id`),
  KEY `fk_img_page` (`page_id`),
  CONSTRAINT `fk_img_copy` FOREIGN KEY (`copy_id`) REFERENCES `stamp_copies` (`copy_id`) ON DELETE CASCADE,
  CONSTRAINT `fk_img_page` FOREIGN KEY (`page_id`) REFERENCES `album_pages` (`page_id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `stamp_issues`
--

DROP TABLE IF EXISTS `stamp_issues`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `stamp_issues` (
  `issue_id` int(11) NOT NULL AUTO_INCREMENT,
  `country_id` int(11) NOT NULL,
  `catalog_number` varchar(64) DEFAULT NULL,
  `title` varchar(255) NOT NULL,
  `issue_year` int(11) DEFAULT NULL,
  `denomination` varchar(64) DEFAULT NULL,
  `item_type` varchar(64) DEFAULT 'Single Stamp',
  `base_value_inr` decimal(12,2) DEFAULT 0.00,
  PRIMARY KEY (`issue_id`),
  KEY `idx_issue_lookup` (`country_id`,`title`(100),`item_type`),
  CONSTRAINT `fk_si_country` FOREIGN KEY (`country_id`) REFERENCES `countries` (`country_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `themes`
--

DROP TABLE IF EXISTS `themes`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `themes` (
  `theme_id` int(11) NOT NULL AUTO_INCREMENT,
  `theme_name` varchar(120) NOT NULL,
  PRIMARY KEY (`theme_id`),
  UNIQUE KEY `theme_name` (`theme_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*M!100616 SET NOTE_VERBOSITY=@OLD_NOTE_VERBOSITY */;

-- Dump completed on 2026-12-21 12:53:33
